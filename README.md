# Database Systems Project (CSCI-GA 2433, Fall 2026)

Team: Chuwen Zhang (cz3781), Huiying Li (hl7001)

Enterprise data architecture of a life and health insurer, from the conceptual model to a running, data-driven application.

| Folder | Content |
|---|---|
| `Part1/` | conceptual model (entity-relationship diagram) and report; project proposal with its e-commerce ER design |
| `Part2/` | logical schema, data lake with real public health data, Supabase deployment scripts, report |
| `Part3/` | physical design, machine learning models, in-database analytics, report |
| `Part4/` | **PolicyFlow**: quote-to-policy web application with automatic model retraining (SQLAlchemy ORM), and the **final project report** |

Start with [`Part4/README.md`](Part4/README.md): the application runs locally after two commands. The final report is [`Part4/Part4_Report.docx`](Part4/Part4_Report.docx).

All customers, contracts and medical texts are synthetic. The county health indicators are public data (CDC PLACES, County Health Rankings, EPA AQS).
