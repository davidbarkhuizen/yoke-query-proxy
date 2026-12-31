# query-proxy

A small local server that puts a question to [brave.ai](https://brave.ai) in a real Chromium window, and returns the answer as Markdown. It needs no API key.

It reads a web page that can change at any time, so it can stop working without warning. Check that Brave's terms allow your use.

## Install

Needed: Linux with a desktop (or `xvfb`, see below), Python 3.11 or newer with `venv` (`python3-venv` on Debian and Ubuntu), and about 1 GB of disk space. It was tested with Python 3.14 on Ubuntu.

```
git clone https://github.com/davidbarkhuizen/yoke-query-proxy
cd yoke-query-proxy
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements.dev.txt
PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/python -m playwright install chromium
```

`PLAYWRIGHT_BROWSERS_PATH=0` keeps Chromium inside `.venv`. **Set it whenever you start the server too**, or the browser is not found. `. cli serve` does not set it, and `. cli venv` needs a command called `python`, so use the commands here.

If the download fails with "disk quota exceeded" or "no space left", `/tmp` is too small. Put `TMPDIR=$PWD/var` in front of the command, after `mkdir -p var`.

To check the installation, without using brave.ai:

```
cd src && ../.venv/bin/python -m pytest -q
```

## Start and stop

In the project folder:

```
PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/python src/entrypoint.py
```

Leave the terminal open. A Chromium window opens for each question, and closes after the answer: do not close it yourself. It is ready when `Uvicorn running on http://127.0.0.1:8081` appears. `yoke can find this server` appears too, or the reason why not.

To stop it, type `exit` and press Enter. If a question is being answered, it stops after that, which can take up to 2 minutes.

**Without a window,** with `xvfb` installed:

```
env -u WAYLAND_DISPLAY XDG_SESSION_TYPE=x11 PLAYWRIGHT_BROWSERS_PATH=0 xvfb-run -a .venv/bin/python src/entrypoint.py
```

Both variables matter: without them, Chromium still opens on a Wayland desktop.

## Update

Stop the server first. Then, in the project folder:

```
git pull
.venv/bin/python -m pip install -r requirements.txt -r requirements.dev.txt
PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/python -m playwright install chromium
```

To remove it, stop it and delete the project folder. Chromium is in there too.

## Use

**In [yoke](https://github.com/davidbarkhuizen/yoke#toolboxes),** turn on its toolbox in `llm.toml`, with `external-llm = "offer"` under `[toolboxes]`. That is all: yoke finds the server by itself while it runs, and needs no address or port. yoke 0.6.0 and older use the interface for other programs below. With another port, they need `address` under `[external-llm]`.

This is how they find each other:

- At each start, the server chooses a free port on 127.0.0.1 and a new secret. It writes both to `$XDG_RUNTIME_DIR/tool-servers/yoke-query-proxy.json`, which only you can read, and deletes that file when it ends.
- Only programs that know the secret can ask there. Web pages cannot. It listens on 127.0.0.1 whatever `host` is in the settings.
- Without `XDG_RUNTIME_DIR`, or if others can use that folder, yoke cannot find the server. It says so when it starts, and other programs can still use it. A desktop session normally sets this variable. In a container or with `su` it can be missing.

Other programs can use this interface too. It is described [in yoke](https://github.com/davidbarkhuizen/yoke/blob/main/docs/spec-tool-servers.md).

**In another program, the simple way, without a secret:**

```
curl -H 'content-type: application/json' \
  -d '{"uuid": "1", "query": "What is the capital of France?"}' \
  http://127.0.0.1:8081/query-external-llm
```

```
{"uuid":"1","answer":"**Paris** is the capital of France."}
```

`uuid` is any text of yours, and comes back with the answer. To ask from a prompt instead, run `.venv/bin/python src/poke_server.py` in a second terminal.

| Request | Does |
|---|---|
| `GET /` | Returns the version and the time |
| `POST /query-external-llm` | Asks brave.ai. Takes `uuid` and `query` |
| `POST /search-internet` | Not written yet: always 501 |

What to expect:

- An answer usually takes 9 to 16 seconds.
- Questions are answered one at a time. Others wait, and that counts towards their time limit.
- Each question stands alone: earlier ones are not known. It has a page of its own, as one that stays open takes more and more memory.
- If you stop waiting, the question is still asked, and later ones wait for it. One from yoke that is still waiting for its turn is not asked any more.
- Tables can get an empty header row, code blocks lose the name of their language, and HTML tags in an answer can be lost.

These are the errors of the simple way:

| Status | Meaning |
|---|---|
| 422 | The request is not right, for example the question is empty |
| 502 | The browser failed, or brave.ai did not answer within 120 seconds. `detail` says why |
| 504 | The browser did not respond within 130 seconds, perhaps as other questions came first |

## Settings

`query-wiki.config.json` is read from the folder in which you start the server, and created there if it is missing. To change the address:

```
{"server": {"host": "127.0.0.1", "port": 8081}}
```

**Keep `host` at `127.0.0.1`.** The simple way has no password, so with `0.0.0.0` anyone on your network can use it. The other settings have no effect yet.

## If something goes wrong

| What you see | What to do |
|---|---|
| `Executable doesn't exist` at the start | Set `PLAYWRIGHT_BROWSERS_PATH=0`, or install Chromium as above |
| `yoke cannot find this server` | The rest of the line says why. See "Use" |
| yoke says `external-llm: no server` | Start the server, and look for `yoke can find this server`. If that does not appear, update it |
| `address already in use` | Another copy is running. This one has no server but does not end by itself: type `exit`, then stop the other, or choose another port |
| 502 with `browser has been closed` | Chromium was closed or crashed. If the next question fails too, stop the server and start it again |
| 502 with `something went wrong there` | brave.ai itself failed. Ask again later |
| 502 with `no answer within 120 seconds` for every question | The page of brave.ai has probably changed. See `wait_for_answer` in `src/browser.py` |
