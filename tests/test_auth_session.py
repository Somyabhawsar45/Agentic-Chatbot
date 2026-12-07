"""Stay signed in (login tokens) and Google account matching."""
from src.langgraphagenticai import auth_session
from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.ui.streamlitui.loadui import short_model_name


def _user(name, email=None):
    return db_utils.create_user(name, name.title(), email or f"{name}@x.test", "hash")


def test_login_token_signs_back_in_and_is_stored_hashed():
    uid = _user("tok_user")
    token = db_utils.create_login_token(uid, days=30)
    assert len(token) >= 40
    assert db_utils.user_for_login_token(token)["id"] == uid
    stored = db_utils._run("SELECT token_hash FROM login_tokens WHERE user_id = ?", (uid,), fetch="all")
    assert stored and all(row["token_hash"] != token for row in stored)     # only the hash is kept

    db_utils.delete_login_token(token)                                     # sign-out
    assert db_utils.user_for_login_token(token) is None


def test_expired_wrong_or_odd_tokens_do_nothing():
    uid = _user("tok_expired")
    old = db_utils.create_login_token(uid, days=-1)
    assert db_utils.user_for_login_token(old) is None
    for bad in (None, "", "nope", 123, "x" * 500):
        assert db_utils.user_for_login_token(bad) is None


def test_username_from_email_is_free_and_never_a_guest_name():
    _user("somyab")
    assert auth_session.username_from_email("Somya.B@gmail.com") == "somyab2"
    assert auth_session.username_from_email("guest_x@gmail.com") == "uguest_x"
    assert auth_session.username_from_email("@weird") == "user"


def test_google_user_gets_matched_by_email_or_a_new_account():
    uid = _user("existing_g", email="Existing@Gmail.com")
    session = auth_session.account_for_google_user("existing@gmail.com", "Ex Isting")
    assert session["id"] == uid and session["google"] is True and session["guest"] is False

    fresh = auth_session.account_for_google_user("brand.new@gmail.com", "Brand New")
    row = db_utils.get_user_by_id(fresh["id"])
    assert row["email"] == "brand.new@gmail.com" and row["name"] == "Brand New" and row["username"] == "brandnew"
    assert auth_session.account_for_google_user("brand.new@gmail.com", "Brand New")["id"] == fresh["id"]

    assert auth_session.account_for_google_user("x@gmail.com", "X", email_verified=False) is None
    assert auth_session.account_for_google_user("", "X") is None


def test_short_model_name():
    assert short_model_name("openai/gpt-oss-20b") == "Fast"
    assert short_model_name("openai/gpt-oss-120b") == "Smart"
    assert short_model_name("llama-3.1-8b-instant") == "Fast"
    assert short_model_name("") == "Model"


class _State(dict):
    """st.session_state stand-in: keys and attributes are the same thing."""
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


def _fake_streamlit(monkeypatch, token):
    import types
    fake = types.SimpleNamespace(session_state=_State(), context=types.SimpleNamespace(url="https://x"))
    monkeypatch.setattr(auth_session, "st", fake)
    monkeypatch.setattr(auth_session, "_saved_login_component",
                        lambda: (lambda **kw: types.SimpleNamespace(token=token)))
    return fake.session_state


def test_saved_login_from_the_browser_signs_in_where_cookies_dont_reach_the_server(monkeypatch):
    # Streamlit Cloud hides cookies from the app: the browser sends the saved token instead
    uid = _user("browser_tok")
    token = db_utils.create_login_token(uid, days=30)
    state = _fake_streamlit(monkeypatch, token)
    assert auth_session.restore_from_browser() is True
    assert state["authenticated_user"]["id"] == uid and state["_netra_token"] == token


def test_a_stale_saved_login_is_cleared_from_the_browser(monkeypatch):
    state = _fake_streamlit(monkeypatch, "x" * 43)
    assert auth_session.restore_from_browser() is False
    assert "authenticated_user" not in state
    assert "localStorage.removeItem" in state[auth_session._PENDING_JS]       # cleared, so no retry loop
    assert auth_session.restore_from_browser.__doc__
    _fake_streamlit(monkeypatch, None)
    assert auth_session.restore_from_browser() is False                       # nothing saved: sign-in page


def test_the_token_is_kept_in_the_cookie_and_local_storage():
    import types
    real = auth_session.st
    try:
        auth_session.st = types.SimpleNamespace(context=types.SimpleNamespace(url="https://x"))
        saved, cleared = auth_session._cookie_js("abc", 60), auth_session._cookie_js("", 0)
    finally:
        auth_session.st = real
    assert "document.cookie" in saved and 'localStorage.setItem("netra_session", "abc")' in saved
    assert "Max-Age=0" in cleared and 'localStorage.removeItem("netra_session")' in cleared
    js = auth_session._SAVED_LOGIN_JS
    assert "localStorage.getItem" in js and 'setTriggerValue("token"' in js and "netra-opening" in js
    assert r"(?:^|;\s*)netra_session=" in js
    # the cover waits for the app (the live server starts the signing-in run a moment late)
    assert "stSidebar" in js and "idleSince" in js
    # the screen shows the app icon itself, sent with the component (not a pale copy of the sign-in logo)
    assert "netra-cover-logo" in js and "data.logo" in js


def test_try_it_now_cover_uses_the_app_icon_too():
    from src.langgraphagenticai.ui.streamlitui.theme import CSS, GUEST_OPENING_JS
    assert "netra-cover-logo" in GUEST_OPENING_JS and ".netra-cover-logo{" in CSS
    script = GUEST_OPENING_JS.split("<script>", 1)[1]
    assert "<span" not in script and "<img" not in script     # scripts with tags in strings are dropped
