# ClinicDesk

ClinicDesk is a conversational front desk for a fictional outpatient clinic. Patients chat with **Mira** to find available times, book a visit, view upcoming appointments, reschedule, or cancel. Mira asks for missing details and waits for confirmation before changing a booking.

Streamlit provides the chat interface, and SQLite stores appointment records. The app runs with rules and templates out of the box. A local Ollama model can interpret requests and rephrase availability and appointment summaries.

## Quick start

Use Git and Python 3.11 or later. The commands below use Python 3.12, which was tested locally with Streamlit 1.68.0.

```sh
git clone https://github.com/pooja-gajjar/clinic-desk.git
cd clinic-desk
# If working from a feature branch, check out that branch before continuing.
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run src/app.py --server.address=127.0.0.1
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501). If you already have the repository, start from its root and skip the clone. On Windows, create the environment with `py -3.12 -m venv .venv` and use `.venv\Scripts\python.exe` in the remaining commands.

Start by asking for a visit with Dr. Rao tomorrow morning. Mira offers available times and asks you to confirm your choice. Use **End Chat** to save the transcript and **Start New Chat** to open a fresh conversation. Use **Options** to switch between demo patients `P100` and `P200` or revisit a past chat for the selected patient.

### Configuration

Set these environment variables before starting Streamlit. [.env.example](.env.example) lists them for reference.

| Variable | Default | Purpose |
| --- | --- | --- |
| `CLINICDESK_DB_PATH` | `data/clinicdesk.sqlite3` | SQLite file. Reuse a writable, persistent path to keep bookings across restarts. Relative paths resolve from the repository root. |
| `CLINICDESK_LLM_MODEL` | Unset | Set to an installed Ollama model name to enable model-assisted chat. |
| `CLINICDESK_LLM_TIMEOUT` | 20 seconds for intent, 8 seconds for wording | Override both model request timeouts with a positive number of seconds. |

The app initializes SQLite on startup and seeds two fictional patients, three fictional doctors, and upcoming slots. It adds missing slots without overwriting existing appointments. Bookings persist across restarts when the database path stays the same. Current and archived chats live in the browser session.

### Optional Ollama setup

Install [Ollama](https://ollama.com/download) on the same host as Streamlit and start it with the default loopback address. If it is already running, skip `ollama serve`. Otherwise, run it in a separate terminal.

```sh
ollama serve
```

With Ollama running, pull the model and launch ClinicDesk from the repository root.

```sh
ollama pull qwen2.5:3b
CLINICDESK_LLM_MODEL=qwen2.5:3b \
  .venv/bin/python -m streamlit run src/app.py --server.address=127.0.0.1
```

ClinicDesk calls [Ollama's chat API](https://docs.ollama.com/api/chat) on `127.0.0.1:11434`. SQLite supplies booking details, and the dialogue engine handles confirmation. If the model is missing, slow, or returns invalid output, the app falls back to rules and templates.

## Deployment

### Prayogshala

For a new Prayogshala pod, clone the repository into `/workspace`. From the ClinicDesk checkout, run the one-time setup in a JupyterLab terminal.

```bash
bash scripts/setup-prayogshala.sh
```

Setup installs and enables Jupyter Server Proxy in the Jupyter Server environment, prepares Ollama and `qwen2.5:3b`, and runs the deploy script. If the proxy was just added or enabled, restart the JupyterLab server once so the extension loads. Set `CLINICDESK_JUPYTER_PYTHON` to the server's Python executable if the launcher uses a wrapper or points to a different environment.

Setup reuses a healthy Ollama server. On a fresh pod it installs Ollama under `/workspace/.clinicdesk-ollama`. If setup starts the server, its rotating log is `/workspace/clinicdesk-ollama.log`.

For regular updates, run the deploy script.

```bash
bash scripts/deploy-prayogshala.sh
```

The script updates `main` on every deployment, installs dependencies, and runs the tests before restarting Streamlit. It checks that the new process is healthy and preserves the existing SQLite and Ollama settings. The default port is `8502`, so open `/proxy/8502/` on your JupyterLab host. Set `CLINICDESK_PORT` if your ClinicDesk instance uses another port.

For a checkout at `/workspace/clinic-desk`, follow the log with:

```bash
tail -F /workspace/clinicdesk-streamlit.log
```

The log rotates at 5 MiB and retains three older files. It contains Streamlit output and Ollama request timings and outcomes, without chat prompts or responses. Alternate ports use a filename such as `clinicdesk-streamlit-8501.log`.

### Self-host with persistent appointments

Run one Streamlit instance on a Linux host with a persistent local disk. Check out the branch or release that contains the Streamlit UI and follow the environment setup in [Quick start](#quick-start). Make the database directory writable by the account that runs the app. Keep the same database path when upgrading or restarting.

```sh
cd /opt/clinicdesk
export CLINICDESK_DB_PATH=/var/lib/clinicdesk/clinicdesk.sqlite3
.venv/bin/python -m streamlit run src/app.py \
  --server.address=127.0.0.1 \
  --server.port=8501 \
  --server.headless=true
```

On a host that uses systemd, create `/etc/systemd/system/clinicdesk.service` with the following content. Create the `clinicdesk` service account first and give it read and execute access to the checkout and virtual environment. `StateDirectory` creates the writable database directory for it.

```ini
[Unit]
Description=ClinicDesk Streamlit
After=network.target

[Service]
User=clinicdesk
WorkingDirectory=/opt/clinicdesk
StateDirectory=clinicdesk
StateDirectoryMode=0750
Environment=CLINICDESK_DB_PATH=/var/lib/clinicdesk/clinicdesk.sqlite3
ExecStart=/opt/clinicdesk/.venv/bin/python -m streamlit run src/app.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now clinicdesk
curl --fail http://127.0.0.1:8501/_stcore/health
```

Use an HTTPS reverse proxy that supports WebSocket upgrades to share the app. Add access control at the proxy for a private demo. Demo patient IDs are selectors, and the app has no patient authentication. Use fictional records only. Keep regular SQLite backups and use the health endpoint to check that Streamlit is responding. See [Streamlit server configuration](https://docs.streamlit.io/develop/api-reference/configuration/config.toml).

To enable Ollama on this host, follow [Optional Ollama setup](#optional-ollama-setup) and keep port `11434` on loopback. Add `Environment=CLINICDESK_LLM_MODEL=qwen2.5:3b` to the service, then run `sudo systemctl daemon-reload` and `sudo systemctl restart clinicdesk`.

### Streamlit Community Cloud demo

In [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy), pick this repository, select the branch with the app, and set the entrypoint to `src/app.py`. Select Python 3.12 in Advanced settings. Leave Ollama disabled for this setup. Use self-hosting with persistent storage when bookings need to survive host rebuilds.

## Architecture

```mermaid
flowchart LR
    UI["Streamlit chat"] --> Dialogue["Dialogue engine"]
    Dialogue --> Service["Appointment service"]
    Service --> SQLite[("SQLite")]
    Dialogue -. "Optional intent and wording" .-> Ollama["Local Ollama"]
```

The dialogue engine tracks offered slots and pending confirmations. The appointment service scopes each booking operation to the selected demo patient. SQLite enforces one confirmed booking per slot. A reschedule keeps the booking ID, and a failed reschedule preserves the original slot.

| Path | Purpose |
| --- | --- |
| [`src/app.py`](src/app.py) | Mira chat interface, patient selection, and chat history |
| [`src/clinicdesk/dialogue.py`](src/clinicdesk/dialogue.py) | Intent handling, conversation state, and confirmation |
| [`src/clinicdesk/service.py`](src/clinicdesk/service.py) | Appointment service API |
| [`src/clinicdesk/database.py`](src/clinicdesk/database.py) | SQLite initialization and fictional seed records |
| [`src/clinicdesk/booking.py`](src/clinicdesk/booking.py) and [`appointment_management.py`](src/clinicdesk/appointment_management.py) | Availability, creation, lookup, rescheduling, and cancellation |
| [`src/clinicdesk/ollama.py`](src/clinicdesk/ollama.py) | Local model requests |
| [`tests/`](tests/) | Dialogue, response, and SQLite tests |

## Development

Run the standard library test suite from the repository root. The tests use temporary databases and do not need a running model.

```sh
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

For a terminal-only example of the dialogue flow, run `.venv/bin/python scripts/demo_chat.py`. It uses the SQLite appointment service on a temporary database with a fixed clock, and simulates a restart.

## Contributors

| Name | BITS ID | GitHub account | GitHub user ID |
| --- | --- | --- | ---: |
| Pooja Gajjar | `2025AA05157` | [@pooja-gajjar](https://github.com/pooja-gajjar) | 49334670 |
| Pradeep M Kodavoor | `2025AA05158` | [@pradeep-kodavoor](https://github.com/pradeep-kodavoor) | 30633187 |
| Nishant Choudhary | `2025AB05013` | [@Code-Nishant](https://github.com/Code-Nishant) | 87940978 |
