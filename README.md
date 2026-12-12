# CollabDocs API

Backend for a collaborative document workspace: Django REST Framework + PostgreSQL.

## Setup
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
createdb collabdocs              # or create the database in pgAdmin
cp .env.example .env             # Windows: copy .env.example .env, then edit it
python manage.py migrate
python manage.py runserver
```
Migrations are committed. After changing models, run `python manage.py makemigrations core`.

## Testing
Import `CollabDocs.postman_collection.json` into Postman and run the folders from top to bottom.
IDs are saved into collection variables automatically.

## Design notes
- There is no login, so requests carry the acting user's ID (`created_by`, `saved_by`, `author`).
  Roles are checked against that ID. This is not real authentication.
- `PUT /api/documents/{id}/` needs `content` and `saved_by`; other fields are optional.
- The update view locks the document row, so concurrent saves get distinct version numbers.
- `_state.adding` is already False in `post_save`, so it is captured in `pre_save`.
- The audit actor is the document's `created_by`, as the spec requires, not the last editor.
- With `DEBUG=True`, the header `X-Demo-Rollback: 1` forces a failure after the document is saved
  to demonstrate that the save and audit log are rolled back.

## Demo video
_Add link here_
