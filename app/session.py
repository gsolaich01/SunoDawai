from fastapi import Cookie, HTTPException


def session(suno_session: str | None = Cookie(None)):
    if not suno_session or len(suno_session) != 43:
        raise HTTPException(401, "Open the main screen to start a session.")
    return suno_session
