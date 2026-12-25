# The browser version

The same app, on a small cloud server, opened from any browser: iPad, work laptop, hotel PC. The desktop app stays
as it is. Your work syncs between the two.

## Set it up on Railway (about 10 minutes, once)

You need a [Railway](https://railway.com) account on the Hobby plan ($5 a month, which includes $5 of usage).

1. **New Project > GitHub repo**, and pick `ValueWorkbench`. If it isn't listed, let Railway see that repo when
   GitHub asks. Choose **Add Variables** rather than Deploy Now.
2. In **Variables**, add `VWB_PASSWORD`. This is what you'll sign in with: at least 10 characters, used nowhere else.
3. Right-click the empty canvas, create a **Volume**, connect it to the service, and set the mount path to `/data`.
   Your work lives there.
4. In the service's **Settings**, turn on **Serverless**, so the server sleeps (and stops costing) when you're not
   using it.
5. Press **Deploy**. The first build takes a few minutes.
6. In **Settings > Networking**, press **Generate Domain**. You can edit the first part of the name.
   For an address of your own, press **Custom Domain** and add the two DNS records it shows.
7. Open the address and sign in. If something is missing, the page says what.

Then link your PC: update the desktop app, open **Settings**, fill in **Browser version** with the address and the
password, and press **Connect**. The first sync copies everything you've done so far.

On the iPad: in Safari, **Share > Add to Home Screen**. It then opens full screen, like an app.

Good to know:

- After a rest, the server takes 10-20 seconds to wake. If the first try shows an error page, reload it.
- The free address ends in `up.railway.app`. A filter that blocks addresses containing "ai" will block it
  ("r**ai**lway"). A custom domain without those letters gets around that.
- The first time you open a company there, it reads the filings again, which takes about 45 seconds.
- Railway deploys again whenever `main` changes. Your work is on the volume, so it stays.
- To change the password, change the variable. Every device has to sign in again, and the PC has to connect again.

## How sync works

The PC calls the server when the app opens, half a minute after you save, when you come back after ten minutes away,
and when you close it. **Settings > Sync now** does it on demand. The browser version never has to reach your PC, so
your PC can be off.

What syncs: every tab's work, named versions, notes, overrides, mappings, targets, the names list, the portfolio, news
edits and library files up to 100 MB. What doesn't: SEC and Yahoo downloads, and the app's own settings and layout.

If you edit the same page on both before a sync:

- Different fields: both edits are kept.
- The same field: the newer one wins. For Buffett Style, Model, Moat and Where to Care, the older copy is saved as a
  version. In notes and long text, lines written on the other device are added under "From your other device:".

## How it's built

`python -m valueworkbench.web` runs the real desktop window with no screen (Qt's "offscreen" mode). `web/mirror.py`
walks its widgets and describes them as data, the page draws that as normal HTML, and taps and typing go back to the
real widgets. So there is one app: a new tab made of ordinary Qt widgets shows up in the browser without extra work.

| File | Job |
|---|---|
| `web/server.py` | web server, sign-in, files, start-up |
| `web/mirror.py` | window -> data, and actions -> window |
| `web/dialogs.py` | file, colour and link dialogs that make sense in a browser |
| `web/static/` | the page itself |
| `sync.py`, `web/sync_http.py`, `ui/syncer.py` | the merge and the PC's calls; the server's half; when the PC syncs |

It is made for one person: one password, one window shared by every device that is signed in.

Try it on your own PC (PowerShell, after `pip install -e ".[web]"`):

```powershell
$env:VWB_PASSWORD = "at least ten characters"; $env:VWB_INSECURE_COOKIE = "1"; $env:VWB_HOST = "127.0.0.1"
$env:VALUEWORKBENCH_HOME = "$env:TEMP\vwb-web"      # its own copy of the data, like the real server
python -m valueworkbench.web                         # then open http://localhost:8765
```
