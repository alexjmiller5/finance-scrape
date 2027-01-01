#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["websockets"]
# ///
"""Checks for `login` - run before trusting a form or 2FA change.

    uv run --script test_login.py
    uv run --script test_login.py --browser

Covers the two things that fail silently and expensively: the Messages
`attributedBody` decoder (a bad one drops the whole message and the login
just hangs waiting for a code that already arrived) and each bank's code
regex against the message formats actually observed in 2026.
"""

import asyncio
import base64
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import os

os.environ["FINANCE_SCRAPE_CONFIG"] = str(Path(__file__).with_name("test_config.toml"))
sys.path.insert(0, str(Path(__file__).parent))

src = Path(__file__).with_name("login").read_text()
head = "\n".join(
    l for l in src.split("class Tab:")[0].splitlines() if not l.startswith("import websockets")
)
ns: dict = {}
exec(head.replace("#!/usr/bin/env -S uv run --script", ""), ns)
decode, FLOWS = ns["_decode_attributed"], ns["FLOWS"]

# Boilerplate abuts the body with no separator - the trap that broke the
# first version, which dropped any run starting with a class name.
BLOB = (
    b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01\x40\x84\x84\x84"
    b"NSMutableAttributedString\x00\x84\x84\x12NSAttributedString"
    b"BofA: DO NOT share this Sign In code. Code 481920."
    b"\x86\x84\x02iI\x00\x84\x84\x0cNSDictionary"
)

MESSAGES = {
    "bofa": ["BofA: DO NOT share this Sign In code. Code 481920.",
             "BofA: Your code is 481920. Call 800.933.6262 with questions."],
    "us_bank": ["U.S. Bank Alerts: 851733 is your code. Do not share. Call 800.872.2657."],
    "everbank": ["EverBank passcode: 123456. DO NOT SHARE."],
    "wells_fargo": ["Wells Fargo Advanced Access code 665511. Never share."],
    "etrade": ["Your E*TRADE verification code is 827713. No one from E*TRADE will ask."],
    "fidelity": ["Fidelity Investments: If anyone asks for this code, STOP. Code is: 698051"],
    "venmo": ["Your Venmo verification code is 314159. Do not share."],
    "bilt": ["Your Bilt verification code is: 271828"],
}
EXPECT = {"bofa": "481920", "us_bank": "851733", "everbank": "123456",
          "wells_fargo": "665511", "etrade": "827713", "fidelity": "698051",
          "venmo": "314159", "bilt": "271828"}


def check_resumed_challenge():
    """An existing MFA page must not restart credentials or resend its code."""
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    flow = {
        "done": "done", "url": "https://bank.example/", "ready": "ready",
        "fill": [("#username", "username")], "item": "fixture", "submit": "#login",
        "twofa": {"wait": "challenge", "code_sel": "#otp", "send": ["request-code"],
                  "submit": "#verify", "sender": "fixture", "regex": r"(\d{6})"},
    }

    class ChallengeTab:
        def __init__(self):
            self.submitted = False
            self.filled = []

        async def js(self, expression):
            assert expression != "request-code", "do not resend a code already on screen"
            if expression == "done":
                return self.submitted
            return True

        async def goto(self, url):
            raise AssertionError("existing challenge must not restart the login")

        async def wait(self, expression, timeout):
            return self.submitted if expression == "done" else True

        async def fill(self, selector, value):
            self.filled.append((selector, value))
            return True

        async def click(self, selector):
            assert selector == "#verify"
            self.submitted = True

    tab = ChallengeTab()
    with patch.dict(module, {"Tab": SimpleNamespace(attach=AsyncMock(return_value=tab)),
                             "op_read": lambda *args: (_ for _ in ()).throw(AssertionError("credential reread")),
                             "sms_code": lambda *args: "123456"}), \
            patch.object(module["asyncio"], "sleep", AsyncMock()):
        assert asyncio.run(module["do_login"]("fixture", flow, 9222)) == "logged in"
    assert tab.filled == [("#otp", "123456")]


def check_authenticated_prompt():
    """Resuming an optional authenticated prompt must not resubmit credentials."""
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    flow = {"done": "done", "url": "https://bank.example/", "ready": "ready",
            "fill": [("#username", "username")], "item": "fixture", "submit": "#login",
            "after_auth_ready": "optional-prompt", "after_auth": "defer-prompt"}

    class PromptTab:
        deferred = False

        async def js(self, expression):
            if expression == "defer-prompt":
                self.deferred = True
            return self.deferred if expression == "done" else True

        async def goto(self, url):
            raise AssertionError("authenticated optional prompt must not restart login")

        async def wait(self, expression, timeout):
            return self.deferred

    tab = PromptTab()
    with patch.dict(module, {"Tab": SimpleNamespace(attach=AsyncMock(return_value=tab)),
                             "op_read": lambda *args: (_ for _ in ()).throw(AssertionError("credential reread"))}):
        assert asyncio.run(module["do_login"]("fixture", flow, 9222)) == "logged in"
    assert tab.deferred


def check_fidelity_blocks_passkey_before_loading():
    """A passkey sheet hangs an unattended login, so it is blocked before the page loads."""
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    calls = []

    class Loaded(Exception):
        pass

    class PasskeyTab:
        async def js(self, expression):
            return False

        async def send(self, method, **params):
            calls.append((method, params.get("source")))

        async def goto(self, url):
            raise Loaded

    with patch.dict(module, {"Tab": SimpleNamespace(attach=AsyncMock(return_value=PasskeyTab()))}):
        try:
            asyncio.run(module["do_login"]("fidelity", module["FLOWS"]["fidelity"], 9222))
        except Loaded:
            pass
    assert ("Page.addScriptToEvaluateOnNewDocument", module["NO_WEBAUTHN_JS"]) in calls, calls


def check_push_approval():
    """An app-approval screen has no code: send one notification and wait for the dashboard."""
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    flow = module["FLOWS"]["fidelity"]
    push = flow["twofa"]["push"]
    assert push in flow["twofa"]["wait"]

    def login(approved):
        clicks = []

        class PushTab:
            async def js(self, expression):
                return expression != flow["done"]

            async def wait(self, expression, timeout):
                return approved if expression == flow["done"] else True

            async def click(self, selector):
                clicks.append(selector)

        with patch.dict(module, {"Tab": SimpleNamespace(attach=AsyncMock(return_value=PushTab())),
                                 "sms_code": lambda *args: (_ for _ in ()).throw(AssertionError("no text is coming"))}), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                result = asyncio.run(module["do_login"]("fidelity", flow, 9222))
            except SystemExit as error:
                result = str(error)
        assert clicks == [push], clicks
        return result

    assert login(True) == "logged in"
    assert "phone approval did not arrive" in login(False)


def check_trusted_click_targets_tab():
    """A hidden owned target must receive focus before trusted mouse input."""
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    tab = object.__new__(module["Tab"])
    tab.js = AsyncMock(return_value=[20, 30])
    tab.send = AsyncMock(return_value={})
    assert asyncio.run(tab.mouse_click("#continue"))
    calls = tab.send.call_args_list
    assert [c.args[0] for c in calls[:2]] == ["Page.bringToFront", "Emulation.setFocusEmulationEnabled"]
    assert calls[1].kwargs == {"enabled": True}
    assert [c.kwargs["type"] for c in calls[2:]] == ["mouseMoved", "mousePressed", "mouseReleased"]


def check_us_bank_session_route():
    """A logged-out redirect containing a dashboard return URL is not a session."""
    cases = [
        ("https://www.usbank.com/logged-out.html#/customer-dashboard", False),
        ("https://onlinebanking.usbank.com/digital/servicing/shellapp/#/customer-dashboard", True),
        ("https://onlinebanking.usbank.com/digital/servicing/shellapp/#/account-dashboard", True),
        ("https://onlinebanking.usbank.com/digital/servicing/shellapp/#/highvolume/edocs/statements", True),
        ("https://onlinebanking.usbank.com/digital/servicing/shellapp/#/customer-dashboard", False, "Sign in"),
        ("https://onlinebanking.usbank.com/auth/logged-out.html?returnTo=customer-dashboard", False),
        ("https://onlinebanking.usbank.com/auth/login/?returnTo=customer-dashboard", False),
        ("https://example.test/digital/servicing/shellapp/#/customer-dashboard", False),
    ]
    code = "const expression=JSON.parse(process.argv[1]);const cases=JSON.parse(process.argv[2]);" \
           "for(const [url,want,body='Profile and settings Log out'] of cases){const location=new URL(url);" \
           "const document={body:{innerText:body}};" \
           "const got=Function('location','document','return ('+expression+')')(location,document);" \
           "if(got!==want)throw Error('incorrect session state for '+url)}"
    ns["subprocess"].run(["bun", "-e", code, ns["json"].dumps(FLOWS["us_bank"]["done"]),
                          ns["json"].dumps(cases)], check=True, capture_output=True, text=True)


def check_trusted_fill_targets_tab():
    """Focus must be enabled before typing into a hidden owned CDP target."""
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    tab = object.__new__(module["Tab"])
    tab.js = AsyncMock(side_effect=[True, 7, False])
    tab.send = AsyncMock(return_value={})
    assert asyncio.run(tab.fill("#username", "fixture"))
    calls = tab.send.call_args_list
    assert [c.args[0] for c in calls[:3]] == [
        "Page.bringToFront", "Emulation.setFocusEmulationEnabled", "Input.insertText"]
    assert calls[1].kwargs == {"enabled": True}


def check_next_references():
    """Successful CLI output must name the intended existing playbook."""
    script = Path(__file__).with_name("login")
    module = {"__name__": "login_test", "__file__": str(script)}
    exec(src.replace("import websockets", ""), module)
    guides = {
        "points": ("chipotle", "american", "amtrak", "amc", "delta", "hilton",
                   "hyatt", "jetblue", "marriott", "qatar", "singapore", "tap", "united"),
        "uber": ("uber", "uber_wallet"),
        "us-bank": ("us_bank",), "wells-fargo": ("wells_fargo",),
        **{name: (name,) for name in ("amazon", "bilt", "bofa", "coinbase", "etrade", "everbank",
                                      "fidelity", "paypal", "venmo")},
    }
    assert {source for group in guides.values() for source in group} == set(module["CONFIG"]["sources"]) - {"public"}
    with patch.dict(module, {"chrome_running": lambda _port: True,
                             "generic_login": AsyncMock(return_value="logged in"),
                             "do_login": AsyncMock(return_value="logged in"),
                             "cleanup": lambda flow, logged_in: "cleanup: fixture"}), \
            patch.dict(module["os"].environ, {"CDP_TARGET": "fixture"}):
        for guide, sources in guides.items():
            for source in sources:
                output = io.StringIO()
                with patch.object(sys, "argv", ["login", source, "--port", "9222"]), \
                        contextlib.redirect_stdout(output):
                    module["main"]()
                next_step = json.loads(output.getvalue())["next"]
                reference = re.search(r"see (references/[^)]+)", next_step).group(1)
                assert reference == f"references/{guide}.md", (source, reference)
                assert reference[len("references/"):-3] in module["PLAYBOOKS"] | {"points"}, (source, reference)


def check_browser_regressions():
    """Real CDP input against isolated, credential-free provider-shaped pages.

    Run with `uv run --script test_login.py --browser`.
    The temporary Chrome profile never navigates to a provider or reads 1P.
    """
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src, module)
    failures = []

    async def exercise(port, target):
        tab = await module["Tab"].attach(port, target_id=target)
        frame = (await tab.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]

        async def page(html):
            await tab.send("Page.setDocumentContent", frameId=frame, html=html)

        async def run_flow(source, html):
            cfg = dict(module["GENERIC"][source])
            cfg.pop("url_re", None)  # Fixtures deliberately stay on about:blank.
            if source in {"american", "amtrak", "chipotle", "united"}:
                cfg.pop("open", None)  # These fixtures start with the form open.
                cfg.pop("open2", None)

            async def goto(_url):
                await page(html)

            async def wait(expression, *_args):
                return await tab.js(expression)

            def sms(sender, *_args, **_kwargs):
                assert sender == {"united": "United", "amtrak": "Amtrak", "chipotle": "Chipotle"}[source]
                return "123456"

            def email(*_args, **_kwargs):
                raise AssertionError("the visible SMS challenge must not wait for email")

            def credential_read(name, field):
                assert name == source, "fixture must never call a live credential service"
                return {"username": "1234567890" if source == "delta" else "member@example.test",
                        "password": "Fixture!234"}[field]

            await page("<p>Not signed in</p>")
            with patch.object(module["Tab"], "attach", AsyncMock(return_value=tab)), \
                    patch.object(tab, "goto", goto), patch.object(tab, "wait", wait), \
                    patch.dict(module, {"op_read": credential_read,
                    "sms_code": sms, "email_code": email,
                    "asyncio": SimpleNamespace(sleep=AsyncMock())}):
                result = await module["generic_login"](source, cfg, port)
            assert result == "logged in"
            assert await tab.js("window.badClicks || 0") == 0

        async def focused_input():
            await page('<input id="user"><script>window.inputHadFocus=false;user.oninput=()=>inputHadFocus=document.hasFocus()</script>')
            assert await tab.fill("#user", "fixture")
            assert await tab.js("inputHadFocus"), "trusted input reached an unfocused target"

        login = """<form id="login" onsubmit="return false"><input name="username"><input type="password">
          <button type="button" onclick="showCode()">Sign In</button></form>"""
        boxes = '<div id="digits">' + ''.join(
            f'<input id="digit{n}" autocomplete="one-time-code" maxlength="1">' for n in range(6)
        ) + '</div>'
        amtrak = login.replace('onclick="showCode()"', 'onclick="if(event.isTrusted)showCode()"') + """<script>window.badClicks=0;function showCode(){document.body.innerHTML=`
          <form><button type="submit" onclick="event.preventDefault();badClicks++">RESEND CODE</button>""" + boxes + """
          <button id="phoneVerificationControl_but_verify_code" type="submit" style="width:120px;height:40px" onclick="event.preventDefault();if([...document.querySelectorAll('#digits input')].map(e=>e.value).join('')==='123456')document.body.innerHTML='Sign Out'"><span hidden>VERIFY CODE</span></button>
          </form>`}</script>"""
        chipotle = login + """<script>window.badClicks=0;function showCode(){if(document.querySelector('#otp')){badClicks++;return}
          document.body.insertAdjacentHTML('beforeend',`<div role="dialog"><input id="otp" autocomplete="one-time-code">
          <div role="button" class="slot-wrapper" tabindex="0" onclick="if(event.isTrusted&&otp.value==='123456')document.body.innerHTML='MY REWARDS'">Verify</div></div>`)}</script>"""
        united = login + """<script>window.badClicks=0;function showCode(){document.body.innerHTML=`
          <form><p>Enter the verification code sent via text.</p>""" + boxes + """
          <button type="button" onclick="if([...document.querySelectorAll('#digits input')].map(e=>e.value).join('')==='123456')document.body.innerHTML='Sign out'">Continue</button></form>`}</script>"""
        american = """<adc-field></adc-field><button disabled id="submit">Log in</button><script>
          customElements.define('adc-field',class extends HTMLElement{connectedCallback(){
          const r=this.attachShadow({mode:'open'});r.innerHTML='<input name="username"><input type="password">';
          for(const i of r.querySelectorAll('input'))i.addEventListener('keyup',e=>{
            if(e.isTrusted&&e.key.length===1)i.dataset.typed='yes';
            submit.disabled=![...r.querySelectorAll('input')].every(x=>x.value&&x.dataset.typed==='yes')})}});
          submit.onclick=()=>document.body.innerHTML='Award miles balance';</script>"""
        # Both live inputs share one id.
        singapore = """<input id="autocomplete_" name="userName"><input id="autocomplete_" type="password"><button onclick="
          if(document.querySelector('[name=userName]').value==='member@example.test')document.body.innerHTML='<div class=dwc--UserPanel__Panel>LOG OUT</div>'">LOG IN</button>"""
        hyatt = """<input name="email"><button onclick="window.badClicks=(window.badClicks||0)+1">SIGN IN WITH EMAIL</button><button onclick="document.body.innerHTML=
          '<form><input name=userId><input name=lastName><input type=password><button type=button onclick=finish()>SIGN IN</button></form>'">SIGN IN WITH PASSWORD</button>
          <script>function finish(){if(document.querySelector('[name=lastName]').value==='Example')document.body.innerHTML='Current point balance 1700'}</script>"""

        delta = """<form onsubmit="return false"><label>SkyMiles Number or Username
          <input name="userId"></label><input type="password">
          <button type="button" onclick="if(document.querySelector('[name=userId]').value==='1234567890'&&document.querySelector('[type=password]').value==='Fixture!234')document.body.innerHTML='12,345 miles';else document.body.innerHTML='Credential validation failed'">Log In</button></form>"""

        async def marriott_detection():
            cfg = module["GENERIC"]["marriott"]
            await page("<p>Sign In or Join</p><p>Earn Marriott Bonvoy points with our partners</p>")
            assert not await tab.js(module["done_js"](cfg)), "public marketing page treated as authenticated"
            await page("<p>Points Balance</p><p>7,000</p>")
            assert await tab.js(module["done_js"](cfg))

        cases = [("owned target focus", focused_input), ("marriott authentication", marriott_detection)]
        cases += [(name, lambda name=name, html=html: run_flow(name, html)) for name, html in [
            ("american", american), ("amtrak", amtrak), ("chipotle", chipotle),
            ("united", united), ("singapore", singapore), ("hyatt", hyatt), ("delta", delta)]]
        try:
            for name, case in cases:
                try:
                    await asyncio.wait_for(case(), 20)
                    print(f"  browser {name}: PASS")
                except (Exception, SystemExit) as error:
                    failures.append(name)
                    print(f"  browser {name}: FAIL: {error}")
        finally:
            await tab.ws.close()

    with tempfile.TemporaryDirectory(prefix="finance-login-test-") as profile:
        process = subprocess.Popen([module["CHROME"], "--headless=new", "--no-first-run", "--disable-extensions",
                                    "--no-default-browser-check", "--remote-debugging-port=0",
                                    f"--user-data-dir={profile}", "about:blank"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            active_port = Path(profile) / "DevToolsActivePort"
            for _ in range(100):
                if active_port.exists():
                    break
                time.sleep(0.1)
            port = int(active_port.read_text().splitlines()[0])
            targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list"))
            target = next(t["id"] for t in targets if t["type"] == "page")
            asyncio.run(exercise(port, target))
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    assert not failures, f"browser regressions: {failures}"


def check_united_completion():
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    expression = module["done_js"](module["GENERIC"]["united"])
    for body, expected in [
        ("SIGN OUT\nMILEAGEPLUS NUMBER: fixture\nMILES\n12,000", True),
        ("Sign out", True),
        ("Sign Out", True),
        ("Enter your MileagePlus number to earn award miles", False),
        ("Sign in for the best experience", False),
    ]:
        script = "globalThis.document={body:{innerText:JSON.parse(process.argv[1])}};console.log(" + expression + ")"
        actual = subprocess.check_output(["node", "-e", script, json.dumps(body)], text=True).strip()
        assert actual == str(expected).lower(), f"United authentication marker misclassified: {body!r}"


def _login_module():
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    return module


def _ran(stdout="", returncode=0):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")


# Subjects observed from each source's own new-login email.
LOGIN_SUBJECTS = {
    "bofa": "Security alert: Your User ID was used to log in from a new device at 6:15 p.m. ET on Sep 09",
    "bilt": "New login on your Bilt account",
    "venmo": "New remembered device added to your account",
    "paypal": "Login from a new device",
    "uber": "New device sign-in",
    "uber_wallet": "New device sign-in",
    "american": "American Airlines: Confirm your AAdvantage account login authentication request",
}


def test_login_mail_allow_and_deny():
    """Only a source's allowlisted login email is archived; a security warning never is."""
    m = _login_module()
    flows = {**m["FLOWS"], **m["GENERIC"]}
    assert {s for s, f in flows.items() if f.get("login_mail")} == set(LOGIN_SUBJECTS)
    verdict = m["mail_verdict"]
    for source, subject in LOGIN_SUBJECTS.items():
        lm = flows[source]["login_mail"]
        allow, only = lm["subject"], lm.get("subject_only", False)
        assert verdict(subject, "<p>You signed in on Chrome.</p>", allow, only) == "archive", source
        for word in ("suspicious", "Fraud", "unauthorized", "locked", "unusual", "declined", "dispute"):
            if not only:  # subject-only sources: test_subject_only_login_mail
                assert verdict(subject, f"<p>We noticed {word} activity.</p>", allow) == "untouched", (source, word)
            assert verdict(f"{subject} - {word}", "", allow, only) == (None if only else "untouched"), (source, word)
    uber = flows["uber"]["login_mail"]["subject"]
    assert verdict("Your Tuesday evening trip with Uber", "receipt", uber) is None
    assert verdict("Online Banking Security Alert - Invalid One-Time PIN", "", flows["bofa"]["login_mail"]["subject"]) is None
    assert verdict("Sign-in attempt from new device", "", flows["venmo"]["login_mail"]["subject"]) is None


def test_login_mail_search_archives_only_clean_matches():
    """One search after a fresh login: archive the clean match, list the warning, ignore the rest."""
    m = _login_module()
    found = {"messages": [
        {"id": "clean", "subject": "New device sign-in", "body": "You signed in."},
        {"id": "warn", "subject": "New device sign-in", "body": "This looked suspicious."},
        {"id": "receipt", "subject": "Your trip with Uber", "body": "Thanks for riding."},
    ]}
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return _ran(json.dumps(found) if cmd[:4] == ["gog", "gmail", "messages", "search"] else "")

    with patch.object(m["subprocess"], "run", side_effect=run), patch.object(m["time"], "sleep"):
        line = m["cleanup"](m["GENERIC"]["uber"], logged_in=True)
    search = calls[0]
    assert "--gmail-no-send" in search and search[4].startswith("in:inbox from:uber.com after:")
    touched = [c for c in calls if c[:3] in (["gog", "gmail", "mark-read"], ["gog", "gmail", "archive"])]
    assert [c[3:4] for c in touched] == [["clean"], ["clean"]]
    assert all("--gmail-no-send" in c for c in touched)
    assert not any(c[:3] == ["gog", "gmail", "trash"] for c in calls)
    assert line == "cleanup: 1 login email archived; 1 left untouched: New device sign-in", line

    calls.clear()
    with patch.object(m["subprocess"], "run", side_effect=run), patch.object(m["time"], "sleep"):
        assert m["cleanup"](m["GENERIC"]["uber"], logged_in=False) == "cleanup: nothing to clean up"
    assert calls == [], "a session that was already live caused no login email"


def test_only_consumed_email_is_archived():
    """email_code and magic_link record exactly the message they used, nothing else in the thread."""
    m = _login_module()
    after = m["datetime"](2026, 10, 8, 12, 0, tzinfo=m["timezone"].utc)
    ms = int(after.timestamp() * 1000)

    def part(text):
        return {"body": {"data": base64.urlsafe_b64encode(text.encode()).decode()}}

    thread = {"messages": [
        {"id": "old", "internalDate": str(ms - 60_000), "payload": {**part("Your code is 111111"), "headers": [{"name": "Subject", "value": "old code"}]}},
        {"id": "news", "internalDate": str(ms + 10_000), "payload": {**part("Fly with us"), "headers": [{"name": "Subject", "value": "Deals"}]}},
        {"id": "used", "internalDate": str(ms + 20_000), "payload": {**part("Your code is 654321"), "headers": [{"name": "Subject", "value": "Your verification code"}]}},
    ]}

    def run(cmd, **kw):
        if cmd[:3] == ["gog", "gmail", "search"]:
            return _ran(json.dumps({"threads": [{"id": "t1"}]}) if "jetblue" in cmd[3] else '[{"id": "aaaaaaaaaaaaaaa1"}, {"id": "aaaaaaaaaaaaaaa2"}]')
        if cmd[:3] == ["gog", "api", "call"]:
            return _ran(json.dumps(thread))
        if cmd[:3] == ["gog", "gmail", "get"]:
            return _ran("https://www.bilt.com/login/email/magic?key=abc" if cmd[3] == "aaaaaaaaaaaaaaa2" else "no link here")
        return _ran()

    with patch.object(m["subprocess"], "run", side_effect=run) as sp:
        assert m["email_code"]("jetblue", after) == "654321"
        assert m["magic_link"](m["FLOWS"]["bilt"]["magic_link"]).endswith("key=abc")
        assert set(m["CONSUMED"]["mail"]) == {"used", "aaaaaaaaaaaaaaa2"}
        sp.reset_mock()
        line = m["cleanup"]({}, logged_in=True)
    touched = [c.args[0] for c in sp.call_args_list]
    assert [c[:3] for c in touched] == [["gog", "gmail", "mark-read"], ["gog", "gmail", "archive"]]
    assert all(sorted(c[3:5]) == ["aaaaaaaaaaaaaaa2", "used"] and c[5] == "--no-input" for c in touched), touched
    assert line == "cleanup: 2 code emails archived", line


def test_magic_link_decodes_mime_html_and_accepts_bilt_fragment():
    """The current magic link lives only in MIME HTML, using a fragment token."""
    for link in ("https://www.bilt.com/login/email/magic#synthetic.token-123",
                 "https://www.bilt.com/login/email/magic?key=synthetic.token-123"):
        m = _login_module()
        encoded = base64.urlsafe_b64encode(
            ('<a href="' + link + '">Confirm sign-in</a>').encode()
        ).decode().rstrip("=")
        doc = {"message": {"payload": {"mimeType": "multipart/alternative", "parts": [
            {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"See HTML confirmation").decode()}},
            {"mimeType": "multipart/related", "parts": [
                {"mimeType": "text/html", "body": {"data": encoded}}]},
        ]}}}
        def run(cmd, **kw):
            return _ran(json.dumps({"threads": [{"id": "aaaaaaaaaaaaaaa1"}]})) if cmd[:3] == ["gog", "gmail", "search"] else _ran(json.dumps(doc))
        with patch.object(m["subprocess"], "run", side_effect=run), patch.object(m["time"], "sleep"), contextlib.redirect_stdout(io.StringIO()) as output:
            got = m["magic_link"](m["FLOWS"]["bilt"]["magic_link"])
        assert got == link, "MIME-only Bilt confirmation link was not recovered intact"
        assert m["CONSUMED"]["mail"] == {"aaaaaaaaaaaaaaa1": "sign-in link"}
        assert output.getvalue() == "", "Sign-in links must not be printed"


def test_sms_code_records_only_the_consumed_chat():
    m = _login_module()
    rows = [("Your Uber code is 4321", None, "+15550000001", 11), ("Uber code 9999", None, "+15550000002", 12)]
    with patch.dict(m, {"_sms_rows": lambda con, ts: rows}), patch.object(m["sqlite3"], "connect"), \
            patch.dict(m, {"CHAT_DB": SimpleNamespace(exists=lambda: True)}):
        assert m["sms_code"]("Uber", r"code is (\d{4})", m["datetime"].now(m["timezone"].utc)) == "4321"
    assert m["CONSUMED"]["sms"] == {"+15550000001": 11}


def test_remote_sms_code_does_not_open_local_messages():
    m = _login_module()
    rows = [("BofA: Your code is 123456", None, "73981", 11)]
    with patch.dict(m["os"].environ, {"SMS_DB_HOST": "test-host"}), \
            patch.object(m["sqlite3"], "connect", side_effect=m["sqlite3"].OperationalError("cannot open")), \
            patch.dict(m, {"_sms_rows": lambda con, ts: rows}):
        assert m["sms_code"]("73981", r"code is (\d{6})", m["datetime"].now(m["timezone"].utc)) == "123456"


def test_sms_mark_read_fallback_and_skip():
    """imsg read where the code was read; the fallback host by handle if that fails; else one skip line."""
    def attempt(env, results):
        m = _login_module()
        m["SMS_READ_FALLBACK"] = "fallback-host"
        m["CONSUMED"]["sms"]["73981"] = 7
        calls, outcomes = [], iter(results)

        def run(cmd, **kw):
            calls.append(cmd)
            return _ran(returncode=next(outcomes))

        with patch.object(m["subprocess"], "run", side_effect=run), patch.dict(m["os"].environ, env, clear=False):
            if "SMS_DB_HOST" not in env:
                m["os"].environ.pop("SMS_DB_HOST", None)
            return m["cleanup"]({}, logged_in=False), calls

    line, calls = attempt({}, [0])
    assert calls == [["imsg", "read", "--chat-id", "7"]] and line == "cleanup: sms chat marked read on this Mac", line

    line, calls = attempt({}, [1, 0])
    assert calls[1][:2] == ["ssh", "-o"] and "fallback-host" in calls[1]
    assert calls[1][-1] == "imsg read --to 73981", "chat ids are per-machine; the fallback host resolves by handle"
    assert line == "cleanup: sms chat marked read on fallback-host", line

    line, calls = attempt({}, [1, 255])
    assert len(calls) == 2 and line.startswith("cleanup: sms mark-read skipped"), line

    line, calls = attempt({"SMS_DB_HOST": "mini-fixture"}, [1])
    assert calls == [["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "mini-fixture", "imsg read --chat-id 7"]]
    assert line.startswith("cleanup: sms mark-read skipped"), line

    m = _login_module()
    with patch.object(m["subprocess"], "run") as sp:
        assert m["cleanup"]({}, logged_in=False) == "cleanup: nothing to clean up"
    sp.assert_not_called()


def test_no_cleanup_flag():
    m = _login_module()
    seen = []
    with patch.dict(m, {"chrome_running": lambda _port: True,
                        "generic_login": AsyncMock(return_value="logged in"),
                        "cleanup": lambda flow, logged_in: seen.append(logged_in) or "cleanup: fixture"}), \
            patch.dict(m["os"].environ, {"CDP_TARGET": "fixture"}):
        for argv, want in ((["login", "uber", "--port", "9222", "--no-cleanup"], []),
                           (["login", "uber", "--port", "9222"], [True])):
            seen.clear()
            err = io.StringIO()
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                m["main"]()
            assert seen == want and ("cleanup:" in err.getvalue()) == bool(want), argv


# What each page showed in the shared agent Chrome on 2026-10-08, signed in and in a
# cookie-less context (names, balances and card numbers replaced with fixtures).
# shadow = text inside open shadow roots, which document.body.innerText never includes.
LIVE_PAGES = {
    "chipotle": [
        ("https://www.chipotle.com/rewards", ("REWARDS\nON REPEAT\nJOIN NOW\n85\nPOINTS\nSIDE TORTILLA\n"
         "YOU'VE GOT\n\n1,515 POINTS\n\nPoints can take 24-48 hours to be added."), "", True),
        ("https://www.chipotle.com/order/rewards", "FIND A CHIPOTLE\nFixture\nMY REWARDS (1)\nYOU'VE GOT\n125 POINTS", "", True),
        ("https://www.chipotle.com/rewards", ("FIND A CHIPOTLE\nSIGN IN / JOIN\nREWARDS\nON REPEAT\nJOIN NOW\n85\n"
         "POINTS\nSIDE TORTILLA\n350\nPOINTS\nCHIPS"), "", False),
    ],
    "uber": [
        ("https://riders.uber.com/trips", ("Uber\nRide\nCourier\nRental Cars\nEat\nActivity\nUpcoming\n"
         "You have no upcoming trips\nReserve ride\nPast\nPersonal\nAll Trips"), "", True),
        ("https://riders.uber.com/trips", "Uber", "", False),
        ("https://auth.uber.com/v2/?next_url=https%3A%2F%2Friders.uber.com%2Ftrips",
         "What's your phone number or email?\nContinue\nor\nContinue with Google", "", False),
        ("https://m.uber.com/go/home", "Uber\nRide\nCourier\nActivity\nGet a ride", "", False),
    ],
    "uber_wallet": [
        ("https://wallet.uber.com/", ("Uber\nUber balances\n$0.00\nGift card\nPayment Methods\nVisa\n"
         "Uber Cash: Multiple balances\nAdd Payment Method\nProfiles"), "", True),
        ("https://auth.uber.com/v2/?next_url=https%3A%2F%2Fwallet.uber.com%2F",
         "What's your phone number or email?\nContinue", "", False),
        ("https://m.uber.com/go/home", "Uber\nRide\nRent\nLogin\nSign up\nGet a ride", "", False),
    ],
    "american": [
        ("https://www.aa.com/homePage.do", "Book\nManage trips / Check-in\nFlight status\nRedeem miles",
         ("ADC-ACCOUNT-DROPDOWN: Fixture , Click for mileage balance and elite status Fixture Name #XXXXXXX "
          "Available award miles: 12,345 Account Log out"), True),
        ("https://www.aa.com/aadvantage-program/profile/account-summary", "Award miles balance\n12,345", "", True),
        ("https://www.aa.com/homePage.do", ("Book\nManage trips / Check-in\nFlight status\nRedeem miles\n"
         "Earn 80,000 bonus miles"), "ADC-HEADER: Plan travel Log in", False),
        ("https://login.aa.com/login?flowId=fixture", "Log in to your account\nNot an AAdvantage member?\nJoin now", "", False),
    ],
}


def test_done_markers_match_live_pages():
    """Each source's logged-in marker matches its signed-in page and nothing a logged-out visitor sees."""
    m = _login_module()
    for source, pages in LIVE_PAGES.items():
        expression = m["done_js"]({**m["GENERIC"][source], "generic": True})
        for href, body, shadow, expected in pages:
            script = ("const [href, body, shadow] = JSON.parse(process.argv[1]);"
                      "const host = {shadowRoot: {textContent: shadow, querySelectorAll: () => []}};"
                      "globalThis.location = {href};"
                      "globalThis.document = {body: {innerText: body}, querySelectorAll: () => shadow ? [host] : []};"
                      "console.log(" + expression + ")")
            actual = subprocess.check_output(["node", "-e", script, json.dumps([href, body, shadow])], text=True).strip()
            assert actual == str(expected).lower(), f"{source} marker misclassified {href}: {body[:40]!r}"
    # Bilt's nav is icons: "wallet" and "Log out" are aria-labels, never innerText.
    for path, body, log_out, expected in (
            ("/rewards/neighborhood", "3.4k pts\nYour benefits in Fixture", True, True),
            ("/rewards/neighborhood", "Sign up / Log in\nComplete login to continue", False, False),
            ("/", "For members\n\nSign up / Log in\n\nYou pay rent\n\n2500 pts", False, False),
            ("/login", "Welcome to Bilt.\nLog in or sign up.", False, False)):
        script = ("const [path, body, logOut] = JSON.parse(process.argv[1]);"
                  "globalThis.location = {pathname: path};"
                  "globalThis.document = {body: {innerText: body}, querySelector: s => logOut && s === '[aria-label=\"Log out\"]' ? {} : null};"
                  "console.log(" + m["FLOWS"]["bilt"]["done"] + ")")
        actual = subprocess.check_output(["node", "-e", script, json.dumps([path, body, log_out])], text=True).strip()
        assert actual == str(expected).lower(), f"bilt marker misclassified {path}"
    # E*TRADE's logged-out redirect carries the account home in its TARGET parameter.
    for url, expected in (
            ("https://us.etrade.com/etx/hw/v2/accountshome", True),
            ("https://us.etrade.com/etx/pxy/login?TARGET=https%3A%2F%2Fus.etrade.com%2Fetx%2Fhw%2Fv2%2Faccountshome", False)):
        script = "const location = new URL(process.argv[1]); console.log(" + m["FLOWS"]["etrade"]["done"] + ")"
        actual = subprocess.check_output(["node", "-e", script, url], text=True).strip()
        assert actual == str(expected).lower(), f"etrade marker misclassified {url}"


def test_fields_sharing_an_id_get_their_own_selectors():
    """singaporeair.com gives both login inputs one id; the password must never land in the username field."""
    m = _login_module()
    script = ("globalThis.CSS = {escape: x => x};"
              "const el = type => ({type, name: type, id: 'same', dataset: {}, offsetParent: {}, getClientRects: () => [1], getAttribute: () => ''});"
              "const user = el('text'), pass = el('password');"
              "globalThis.document = {querySelectorAll: s => s === '#same' ? [user, pass] : s === 'input' ? [user, pass]"
              " : s === 'input[type=password]' ? [pass] : []};"
              "console.log(JSON.stringify([" + m["GENERIC_JS"]["user"].rstrip(";") + ", " + m["GENERIC_JS"]["pass"].rstrip(";") + "]))")
    user, password = json.loads(subprocess.check_output(["node", "-e", script], text=True))
    assert user and password and user != password, (user, password)


def test_generic_login_already_live_after_navigation():
    """A live session found only after opening the source's page is reported, not a missing login form."""
    m = _login_module()
    cfg = {**m["GENERIC"]["chipotle"], "generic": True}
    done = m["done_js"](cfg)

    class LiveTab:
        landed = False

        async def js(self, expression):
            return self.landed if expression == done else (0 if "innerText.length" in expression else "")

        async def goto(self, url):
            self.landed = True

        async def send(self, *args, **kw):
            return {}

        async def fill(self, *args, **kw):
            raise AssertionError("no form to fill on a live session")

    with patch.dict(m, {"Tab": SimpleNamespace(attach=AsyncMock(return_value=LiveTab())),
                        "op_read": lambda *args, **kw: "fixture"}), \
            patch.object(m["asyncio"], "sleep", AsyncMock()):
        assert asyncio.run(m["generic_login"]("chipotle", cfg, 9222)).startswith("already logged in")


BOILERPLATE = ("<p>If you don't recognize this activity, it may be unauthorized or suspicious - "
               "report fraud to us right away.</p>")


def test_subject_only_login_mail():
    """BofA, Venmo and PayPal bodies always name fraud: their exact confirmation subject decides, the body is ignored."""
    m = _login_module()
    flows, verdict = {**m["FLOWS"], **m["GENERIC"]}, m["mail_verdict"]
    assert {s for s, f in flows.items() if (f.get("login_mail") or {}).get("subject_only")} == {"bofa", "venmo", "paypal"}
    for source in ("bofa", "venmo", "paypal"):
        lm = flows[source]["login_mail"]
        assert verdict(LOGIN_SUBJECTS[source], BOILERPLATE, lm["subject"], True) == "archive", source
    bofa, venmo = flows["bofa"]["login_mail"]["subject"], flows["venmo"]["login_mail"]["subject"]
    assert verdict("Security alert: Your User ID was used to log in from a new device at 10:09 a.m. ET on Oct 26",
                   BOILERPLATE, bofa, True) == "archive"
    # Real alerts carry other subjects and are never touched.
    for subject, allow in (("Sign-in attempt from new device", venmo), ("Venmo password changed", venmo),
                           ("New remembered device added to your account - unrecognized location", venmo),
                           ("Online Banking Security Alert - Invalid One-Time PIN", bofa),
                           ("Security alert: Your User ID was used to log in from a new device - suspicious", bofa)):
        assert verdict(subject, "", allow, True) is None, subject
    # The other sources still read the body.
    assert verdict(LOGIN_SUBJECTS["uber"], BOILERPLATE, flows["uber"]["login_mail"]["subject"]) == "untouched"

    found = {"messages": [
        {"id": "routine", "subject": LOGIN_SUBJECTS["venmo"], "body": BOILERPLATE},
        {"id": "alert", "subject": "Sign-in attempt from new device", "body": BOILERPLATE},
    ]}
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return _ran(json.dumps(found) if cmd[:4] == ["gog", "gmail", "messages", "search"] else "")

    with patch.object(m["subprocess"], "run", side_effect=run), patch.object(m["time"], "sleep"):
        line = m["cleanup"](flows["venmo"], logged_in=True)
    assert [c[3:4] for c in calls if c[:3] in (["gog", "gmail", "mark-read"], ["gog", "gmail", "archive"])] == [["routine"]] * 2
    assert line == "cleanup: 1 login email archived; 0 left untouched", line


def check_generic_existing_ready_form():
    module = {"__name__": "login_test", "__file__": str(Path(__file__).with_name("login"))}
    exec(src.replace("import websockets", ""), module)
    cfg = {"item": "fixture", "url": "https://example.test/", "open_selector": "#open",
           "open_ready": "ready", "submit_selector": "#login", "done_selector": "#account", "trusted_submit": True}
    assert module["done_js"](cfg) == "!!document.querySelector(\"#account\")"

    class ReadyTab:
        done = False
        clicks = 0
        async def goto(self, url): pass
        async def wait(self, expr, timeout=45): return True
        async def fill(self, selector, value, **kwargs): return True
        async def mouse_click(self, selector):
            assert selector == "#login", "an already open form must not toggle the navbar opener"
            self.clicks += 1
            assert self.clicks == 1, "explicit trusted submit must never get a second fallback click"
            self.done = True
            return True
        async def js(self, expr):
            assert expr != module["GENERIC_JS"]["overlays"], "generic Close must not dismiss a ready login panel"
            if expr == module["done_js"](cfg): return self.done
            if expr == "ready": return True
            if expr == module["GENERIC_JS"]["pass"]: return "#password"
            if expr == module["GENERIC_JS"]["user"]: return "#username"
            if expr == "location.href + '|' + document.body.innerText.length": return "fixture"
            return False
    tab = ReadyTab()
    with patch.object(module["Tab"], "attach", AsyncMock(return_value=tab)), \
         patch.dict(module, {"op_read": lambda *args, **kwargs: "fixture"}), \
         patch.object(module["asyncio"], "sleep", AsyncMock()):
        assert asyncio.run(module["generic_login"]("fixture", cfg, 9222)) == "logged in"


def main() -> int:
    check_generic_existing_ready_form()
    etrade_mfa = FLOWS['etrade']['twofa']
    assert '#send-otp-btn' in etrade_mfa['wait']
    assert '#otp' in etrade_mfa['code_sel']
    assert '#verify-otp-btn' in etrade_mfa['submit_js']
    assert '#Yes' in etrade_mfa['before_submit']
    test_done_markers_match_live_pages()
    test_fields_sharing_an_id_get_their_own_selectors()
    test_generic_login_already_live_after_navigation()
    test_subject_only_login_mail()
    test_login_mail_allow_and_deny()
    test_login_mail_search_archives_only_clean_matches()
    test_only_consumed_email_is_archived()
    test_magic_link_decodes_mime_html_and_accepts_bilt_fragment()
    test_sms_code_records_only_the_consumed_chat()
    test_remote_sms_code_does_not_open_local_messages()
    test_sms_mark_read_fallback_and_skip()
    test_no_cleanup_flag()
    check_united_completion()
    check_next_references()
    check_resumed_challenge()
    check_authenticated_prompt()
    check_fidelity_blocks_passkey_before_loading()
    check_push_approval()
    check_trusted_click_targets_tab()
    check_us_bank_session_route()
    check_trusted_fill_targets_tab()
    tap = ns["GENERIC"]["tap"]
    assert tap["url"] == "https://www.flytap.com/en-us", "TAP's old /login route returns HTTP 404"
    assert tap["open_selector"] == "[aria-label='Login']"
    assert "#loginPassword" in tap["open_ready"]
    import finance_config
    with patch.object(finance_config.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="test value\n", stderr="")) as run:
        assert ns["op_read"]("bofa", "field with spaces") == "test value"
        assert run.call_args.args[0] == ["fixture-credential", "fixture/bofa", "field with spaces"]
        assert _login_module()["totp_code"]("bofa") == "test value"
        assert run.call_args.args[0] == ["fixture-credential", "fixture/bofa", "otp"]
    try:
        ns["op_read"]("unconfigured", "password")
    except SystemExit as error:
        assert "sources.unconfigured.item" in str(error), error
    else:
        raise AssertionError("a missing item must stop the run and name the setting")

    pages = [{"id": "other", "url": "https://example.org"},
             {"id": "bank", "url": "https://bank.example/login"}]
    select_page = ns["select_page"]
    assert select_page(pages, "bank")["id"] == "bank"
    assert select_page(pages, "missing") is None
    assert select_page(pages, "", "absent") is None
    assert select_page(pages, "bank", "bank.example")["id"] == "bank"
    assert select_page(pages, "bank", "magic") is None

    body = decode(BLOB)
    assert "481920" in body, f"decoder lost the message body: {body!r}"
    assert "NSAttributed" not in body and "streamtyped" not in body, f"boilerplate survived: {body!r}"
    assert decode(None) == "" and decode(b"") == ""
    print(f"decoder: {body!r}")

    for name, msgs in MESSAGES.items():
        rx = re.compile(FLOWS[name]["twofa"]["regex"])
        for msg in msgs:
            m = rx.search(msg)
            got = m.group(1) if m else None
            assert got == EXPECT[name], f"{name}: got {got!r} from {msg!r}"
        print(f"  {name:<12} -> {EXPECT[name]}")

    # The specific near-miss that motivated BofA's regex: a naive \b\d{6}\b
    # matches the bank's own phone number before it reaches the code.
    naive = re.compile(r"\b(\d{6})\b").search("BofA: Your code is 481920. Call 800.933.6262.")
    assert naive and naive.group(1) == "481920", "sanity"
    assert re.compile(FLOWS["bofa"]["twofa"]["regex"]).search(
        "BofA: DO NOT share this Sign In code. Call 800.933.6262. Code 481920."
    ).group(1) == "481920", "BofA regex must skip the phone number"

    # Every flow must be internally complete, or the login hangs at runtime.
    for name, flow in FLOWS.items():
        for key in ("item", "url", "ready", "fill", "submit", "done"):
            assert flow.get(key), f"{name}: flow is missing {key!r}"
        if tf := flow.get("twofa"):
            assert (tf.get("sender") or ns["CONFIG"]["sources"][name].get("sms_sender")) and tf.get("regex"), f"{name}: 2FA needs sender + regex"
            assert tf.get("code_sel") or tf.get("code_sel_js"), f"{name}: 2FA needs a code field"
            assert tf.get("submit") or tf.get("submit_js"), f"{name}: 2FA needs a submit"
    ports = {name: values["port"] for name, values in ns["CONFIG"]["sources"].items() if "port" in values}
    assert set(ports) == set(FLOWS) | set(ns["GENERIC"]) and len(set(ports.values())) == len(ports), "every flow needs its own fixed port"
    print(f"\nall {len(FLOWS)} flows structurally complete")
    if "--browser" in sys.argv:
        check_browser_regressions()
    return 0


if __name__ == "__main__":
    sys.exit(main())
