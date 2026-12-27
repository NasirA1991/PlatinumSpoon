# Contributing to PlatinumSpoon

Looking for installation help? Start with the [ready-to-run downloads](README.md#install) or [troubleshooting guide](docs/usage.md#troubleshooting).

## Report a problem

Search [existing issues](https://github.com/NasirA1991/PlatinumSpoon/issues) first. If you open a new issue, include

- Your OS, PlatinumSpoon version and installation method.
- The host name or file type, the steps you took and what you expected.
- What happened instead, including the queue status and any relevant error text.

**Copy Error Details** copies the selected error and masks URLs. Older versions can include links and unrelated log entries. Review the text and screenshots before sharing. Remove tokens, private links and personal paths. Avoid uploading history, backups or entire logs.

For feature requests, describe the task you want to accomplish and where the current workflow gets in the way.

## Run from source

Install Git and Python. Python 3.13 matches the Windows and Linux release builders. Use a virtual environment so the dependencies stay local to your checkout.

```sh
git clone https://github.com/NasirA1991/PlatinumSpoon.git
cd PlatinumSpoon
```

**Linux or macOS**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python platinumspoon.py
```

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe platinumspoon.py
```

The remaining commands assume an activated environment. On Windows you can substitute `.\.venv\Scripts\python.exe` for `python`.

For browser checks, the app looks for Chromium, Chrome, Edge or Brave. If none is found, close the app and install a browser in Playwright's cache with the following commands. Playwright is an optional install tool and is separate from the runtime requirements.

```sh
python -m pip install playwright
python -m playwright install chromium
```

For extraction on Linux and macOS, install a 7-Zip command such as `7z` or `7zz`. The checkout includes 7-Zip for Windows.

### Command line

The separate `downloader.py` script reads a text file with one trusted FuckingFast, DataNodes or BZZHR link per line. It derives output names from the links and runs in the current directory. Keep the hidden `.platinumspoon-*.json` progress record beside an unfinished file to resume it. The script returns a nonzero exit status if any file fails.

```sh
python /path/to/PlatinumSpoon/downloader.py link.txt
```

Use the desktop app for FileKeeper, direct links, parallel connections within a file and extraction.

## Test your changes

The suite uses standalone Python scripts. Standard `unittest` discovery can report success with zero tests. Install 7-Zip to exercise the archive tests. Install the runtime dependencies in `requirements.txt`. The Qt integration tests run offscreen with a temporary home directory. CI runs on Python 3.11 and 3.13.

From the repository root in Bash, run

```bash
for t in test_*.py; do
    echo "== $t =="
    python "$t" || exit 1
done
python scripts/check_versions.py
```

In PowerShell, run

```powershell
foreach ($test in Get-ChildItem test_*.py) {
    .\.venv\Scripts\python.exe $test.FullName
    if ($LASTEXITCODE -ne 0) { throw $test.Name }
}
.\.venv\Scripts\python.exe scripts/check_versions.py
```

Also exercise the affected workflow in the desktop app. For transfer changes, compare the downloaded contents with a known file after a pause, restart and resume. For UI changes, attach a screenshot or regenerate the [demo screenshots](packaging/README.md#screenshots).

## Add a download host

Download hosts are implemented as providers in the Qt-free `host_providers` package. Follow the [provider guide](docs/v1.8/PROVIDER_GUIDE.md): it explains the contract, registration, domain handling, session boundaries, cancellation and errors, and walks a complete fictional host end to end with an offline test you can run before opening a pull request.

## Submit a change

Branch from `main` and open a focused pull request against `main`. Explain the problem, solution and checks you ran. Include a regression test for a bug fix. Update `requirements.txt` and affected packaging scripts if you introduce a dependency.

Leave version bumps to maintainers. See the [release checklist](MAINTAINING.md#releasing) and [packaging guide](packaging/README.md).
