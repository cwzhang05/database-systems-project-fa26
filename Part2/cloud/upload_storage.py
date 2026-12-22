"""
Upload the local data lake to Supabase Storage (the cloud copy of the lake).

    $env:SUPABASE_URL = 'https://<project-ref>.supabase.co'
    $env:SUPABASE_KEY = '<secret key>'          # Settings > API Keys > Secret key (never the publishable key)
    python cloud/upload_storage.py

One private bucket is created per lake zone (raw, cleansed, curated, documents), mirroring the
ADLS Gen2 file systems of the target architecture. Every file under datalake/<zone>/ is uploaded with
its folder path unchanged (e.g. raw/cdc_places/places_county/ingest_date=2026-11-18/places_county.csv),
so the StorageURI values in the Dataset table still point to the right object.
Files up to 6 MB are sent in one request; larger files use the resumable (TUS) upload in 6 MB chunks.
Re-running is safe: existing buckets are kept and existing files are overwritten (x-upsert).
Only the Python standard library is used. The key is read from the environment, never printed.
"""
import base64
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LAKE = Path(__file__).resolve().parent.parent / 'datalake'   # Part2/datalake
ZONES = ('raw', 'cleansed', 'curated', 'documents')         # one bucket per zone
CHUNK = 6 * 1024 * 1024                                     # TUS chunk size required by Supabase (6 MB)
# content types for the lake files (fixed here because Windows may map .csv to Excel in its registry)
for ctype, ext in (('text/csv', '.csv'), ('text/plain', '.txt'), ('application/zip', '.zip'),
                   ('application/json', '.json'), ('application/vnd.apache.parquet', '.parquet')):
    mimetypes.add_type(ctype, ext)


def request(method, url, key, body=None, content_type='application/json', upsert=False, extra=None):
    """Send one HTTP request to the Storage API; returns (status, response text, response headers).
    Network errors (connection reset, TLS cut-off) are retried three times before giving up."""
    headers = {'apikey': key, 'Content-Type': content_type}
    if key.startswith('eyJ'):
        # legacy service_role key (a JWT): the API also expects it as a bearer token.
        # New secret keys (sb_secret_...) go only in the apikey header, as Supabase recommends.
        headers['Authorization'] = 'Bearer ' + key
    if upsert:
        headers['x-upsert'] = 'true'                    # overwrite the object if it already exists
    headers.update(extra or {})
    for attempt in range(1, 4):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.status, r.read().decode('utf8', 'replace'), r.headers
        except urllib.error.HTTPError as e:             # 4xx / 5xx: return the error text to the caller
            return e.code, e.read().decode('utf8', 'replace'), e.headers
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            if attempt == 3:
                raise
            print(f'      network error ({e}); retry {attempt} of 2 in {5 * attempt} s')
            time.sleep(5 * attempt)


def b64(text):
    return base64.b64encode(text.encode()).decode()


def upload_resumable(api, key, bucket, name, data, ctype):
    """Upload a file larger than 6 MB with the TUS resumable protocol, as Supabase recommends:
    one POST creates the upload, then PATCH requests send it in 6 MB chunks. A chunk that fails is
    sent again; the server reports how much it already has (Upload-Offset)."""
    tus = {'Tus-Resumable': '1.0.0'}
    meta = f'bucketName {b64(bucket)},objectName {b64(name)},contentType {b64(ctype)},cacheControl {b64("3600")}'
    status, text, hdr = request('POST', api + '/upload/resumable', key, b'', 'application/octet-stream', upsert=True,
                                extra={**tus, 'Upload-Length': str(len(data)), 'Upload-Metadata': meta})
    if status != 201:
        return status, text
    location = urllib.parse.urljoin(api + '/', hdr['Location'])   # URL of this upload session
    if api.startswith('https://') and location.startswith('http://'):
        location = 'https://' + location[len('http://'):]           # always stay on TLS
    offset = 0
    while offset < len(data):
        chunk = data[offset:offset + CHUNK]
        status, text, hdr = request('PATCH', location, key, chunk, 'application/offset+octet-stream',
                                    extra={**tus, 'Upload-Offset': str(offset)})
        if status == 409:                               # offset mismatch after a retried chunk:
            status, text, hdr = request('HEAD', location, key, None, 'application/octet-stream', extra=tus)
            if status not in (200, 204):                # ask the server how much it has and go on from there
                return status, text
        elif status not in (200, 204):
            return status, text
        offset = int(hdr['Upload-Offset'])             # bytes the server has stored so far
    return 200, 'ok'


def main():
    base = os.environ.get('SUPABASE_URL', '').rstrip('/')
    key = os.environ.get('SUPABASE_KEY', '')
    if not base or not key:
        sys.exit(__doc__)                                # print usage and stop
    api = base + '/storage/v1'
    summary = []
    for zone in ZONES:
        # 1) create the bucket as private (public = false: files are only reachable with a key or a signed URL)
        status, text, _ = request('POST', api + '/bucket', key,
                                  json.dumps({'id': zone, 'name': zone, 'public': False}).encode())
        if status in (401, 403):
            sys.exit(f'Storage API refused the key (HTTP {status}): {text}\n'
                     'Use the Secret key (or the legacy service_role key) from Settings > API Keys.')
        if status >= 300 and 'already exists' not in text.lower() and 'duplicate' not in text.lower():
            sys.exit(f'could not create bucket {zone} (HTTP {status}): {text}')
        # 2) upload every file of the zone with its relative path as the object name
        files = sorted(p for p in (LAKE / zone).rglob('*') if p.is_file())
        size = 0
        for p in files:
            name = p.relative_to(LAKE / zone).as_posix()               # path inside the bucket
            url = f'{api}/object/{zone}/' + urllib.parse.quote(name, safe='/=')
            ctype = mimetypes.guess_type(p.name)[0] or 'application/octet-stream'
            data = p.read_bytes()
            print(f'      {zone}/{name}  ({len(data) / 1e6:.1f} MB)')
            if len(data) > CHUNK:                      # large file: resumable upload in 6 MB chunks
                status, text = upload_resumable(api, key, zone, name, data, ctype)
            else:                                       # small file: one standard upload request
                status, text, _ = request('POST', url, key, data, ctype, upsert=True)
            if status >= 300:
                sys.exit(f'upload of {zone}/{name} failed (HTTP {status}): {text}')
            size += p.stat().st_size
        summary.append((zone, len(files), size))
        print(f'uploaded bucket {zone:<10} {len(files):>3} files  {size / 1e6:6.1f} MB')
    # 3) totals: evidence for the report that the whole lake is in the cloud
    print(f"{'total':<17} {sum(s[1] for s in summary):>3} files  {sum(s[2] for s in summary) / 1e6:6.1f} MB")


if __name__ == '__main__':
    main()
