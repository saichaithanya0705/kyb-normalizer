# Run it locally on Windows (PowerShell)

Goal: run the tests, then run one **real** check against GLEIF (no API key
needed). Companies House and OpenSanctions stay off, because they need keys.

## Two modes

| | How to choose it | What answers |
|---|---|---|
| Sample (default) | no flag, or `KYB_MODE=fixtures` | the synthetic files in `fixtures/` |
| Live | `--live` on the CLI, or `KYB_MODE=live` for the server | the real vendor APIs |

`--vendors gleif` (CLI) or `KYB_VENDORS=gleif` (server) runs only GLEIF.

## 1. Check you have Git and Python 3.11+

```powershell
git --version
```

```powershell
py --version
```

If either is missing, install Git for Windows and Python from python.org
(tick "Add python.exe to PATH"), then open a new PowerShell window.

## 2. Clone the repo

```powershell
git clone https://github.com/saichaithanya0705/kyb-normalizer.git
```

```powershell
cd kyb-normalizer
```

The repo is private, so Git opens a browser window to sign in to GitHub the
first time.

## 3. Make a virtual environment and activate it

```powershell
py -m venv .venv
```

```powershell
.\.venv\Scripts\Activate.ps1
```

Why: a venv keeps this project's packages separate from everything else on
your PC. Your prompt now starts with `(.venv)`.

If PowerShell says running scripts is disabled, run this, then activate again.
It only affects the current window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 4. Install

```powershell
python -m pip install -e ".[dev]"
```

Why `-e` (editable): your code changes take effect without reinstalling.

## 5. Run the tests

```powershell
python -m pytest -q
```

Expect `45 passed`. These run offline against the sample data.

## 6. A sample-data check

```powershell
python -m kyb.cli --name "Borealis Trade Solutions" --country GB
```

Expect `Risk: high (score 100, hard_stop=True, complete=True)` with two
sanctions reasons. This proves the whole pipeline works before any network.

## 7. A live check against GLEIF

Tesco PLC, by its Companies House number:

```powershell
python -m kyb.cli --reg 00445790 --country GB --live --vendors gleif
```

A good result looks like:

```
mode=live vendors=gleif
Vendors:
  gleif            ok        attempts=1 ...ms
Profile:
  legal name           TESCO PLC   [from gleif]
  status               active   [from gleif]
  registration no.     00445790   [from gleif]
  LEI                  2138002P5RNKC5W2JZ46   [from gleif]
  ...
Risk: medium (score ..., hard_stop=False, complete=False)
  +0   sanctions screening did not run (not enabled); result cannot be low risk
```

`complete=False` and `medium` are correct here: sanctions screening was
switched off, and the service refuses to call an unscreened company low risk.

Two more lookups, to exercise the other GLEIF code paths:

```powershell
python -m kyb.cli --lei 2138002P5RNKC5W2JZ46 --country GB --live --vendors gleif
```

```powershell
python -m kyb.cli --name "Tesco PLC" --country GB --live --vendors gleif
```

To see exactly what GLEIF sent next to what the adapter mapped:

```powershell
python -m kyb.cli --reg 00445790 --country GB --live --vendors gleif --show-raw
```

## 8. The same through the API server

```powershell
$env:KYB_MODE = "live"; $env:KYB_VENDORS = "gleif"
```

```powershell
uvicorn kyb.main:app --reload
```

Open `http://localhost:8000/docs`, choose `POST /v1/kyb/check`, then
"Try it out", with body `{"registration_number": "00445790", "country": "GB"}`.

Or from a second PowerShell window (`curl` in PowerShell is a different
command, so use `Invoke-RestMethod`):

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/kyb/check -ContentType "application/json" -Body '{"registration_number":"00445790","country":"GB"}' | ConvertTo-Json -Depth 10
```

Back to sample mode: stop the server with Ctrl+C, then:

```powershell
Remove-Item Env:KYB_MODE, Env:KYB_VENDORS
```

## 9. If something fails

Send back the full output of the command that failed and of `python --version`.

- `gleif failed ... ConnectError` or `timeout`: the PC could not reach
  api.gleif.org (network, firewall, VPN or proxy).
- `gleif no_match`: GLEIF answered but nothing matched; send the `--show-raw`
  output so the matching rule can be checked against the real response.
- `gleif failed ... KeyError`: GLEIF's response shape differs from the
  adapter's mapping; send the `--show-raw` output.
