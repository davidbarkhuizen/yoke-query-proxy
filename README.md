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

Leave the terminal open. A Chromium window opens for each question, and closes after the answer: do not close it yourself. It is ready when `Uvicorn running on http://127.0.0.1:8081` appears.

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

**In [yoke](https://github.com/davidbarkhuizen/yoke#toolboxes),** turn on its toolbox in `llm.toml`, with `external-llm = "offer"` under `[toolboxes]`. With another port, set `address` under `[external-llm]` too.

**In another program:**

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
- If you stop waiting, the question is still asked, and later ones wait for it.
- Tables can get an empty header row, code blocks lose the name of their language, and HTML tags in an answer can be lost.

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

**Keep `host` at `127.0.0.1`.** The server has no password, so with `0.0.0.0` anyone on your network can use it. The other settings have no effect yet.

## If something goes wrong

| What you see | What to do |
|---|---|
| `Executable doesn't exist` at the start | Set `PLAYWRIGHT_BROWSERS_PATH=0`, or install Chromium as above |
| `address already in use` | Another copy is running. This one has no server but does not end by itself: type `exit`, then stop the other, or choose another port |
| 502 with `browser has been closed` | Chromium was closed or crashed. If the next question fails too, stop the server and start it again |
| 502 with `something went wrong there` | brave.ai itself failed. Ask again later |
| 502 with `no answer within 120 seconds` for every question | The page of brave.ai has probably changed. See `wait_for_answer` in `src/browser.py` |
