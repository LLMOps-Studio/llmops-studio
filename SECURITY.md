# Security

## Report a problem

Use **Security > Report a vulnerability** on the GitHub page of this repository. Do not open a public issue. Tell us the version, the steps and the result.

The newest release gets the fixes.

## What Evenbeam does

| Part | Protection |
|---|---|
| Sign-in | Passwords are argon2id hashes. Sessions, API keys and invite links are in the database as hashes only. Wrong passwords make the next try slower. |
| Browser | The session cookie is HttpOnly. Each change needs a CSRF token. The UI sends a Content-Security-Policy, and no other site can put it in a frame. |
| Rights | Each request checks the role of the user in the project. A project that you do not see gives 404. |
| Provider keys | The gateway keeps them encrypted. The app never shows a key again. |
| Texts in the database | Encrypted: display names, reasons and details of the audit log, notes, errors, answers of runs and trace rows. |
| Your own check service, messages | An admin allows each address. Evenbeam signs the request, follows no redirect and calls no internal address. |
| Files | Size limit, type check, and a stored name that comes from the content. |
| Delete | A delete keeps the row in the database. The audit log has who did it. |
| Containers | The Python services and the gateway do not run as root. The containers of Evenbeam have only the Linux rights that they need. Only the UI port is open to the network. |

## What you must do

- **Put HTTPS in front of the UI** when other computers use it. Then set `STUDIO_COOKIE_SECURE=true` and `UI_BIND=127.0.0.1`.
- **Keep the key file.** `studio.key` in the uploads volume opens the encrypted texts. Without it they are lost. `make backup` puts it in `secrets/data-keys/`: keep that folder in another place than the copies.
- Keep `DEV_PORTS_BIND` at `127.0.0.1`. ChromaDB, MLflow and Ollama have no sign-in.

## What is not protected

- Usernames, the names of agents and projects, prompts and workflows are not encrypted in the database. Dataset and trace files on the disk are not encrypted. Use an encrypted disk for them.
- A person with root access to the server can read the key file and so the texts.
- ChromaDB 0.5.3 has a known problem without a fix in that series. It listens only on this computer and in the network of the stack.
