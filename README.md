# Briefroom · Agency Client Portal

Each client has one workspace. Agency users can set or edit its project name beneath the heading.

Use Python 3.10+. From this folder:

```powershell
python -m pip install -r requirements.txt
python -m flask --app portal add-user studio --agency
python -m flask --app portal add-user acorn
python -m flask --app portal run --port 8114
```

Set a distinct password for each account at the prompt. At http://127.0.0.1:8114 sign in as `studio`, open `acorn`, and publish an update, dated milestone, or file. Sign in as `acorn` to see only that workspace. Run `python -B -m unittest` to check the flow, including blocked cross-client downloads.

Data and uploads live in `instance/portal.sqlite3`; keep it private and back it up with the app stopped. This is a local demo. Use HTTPS, secure cookies, login throttling and a production WSGI server before hosting for real clients.
