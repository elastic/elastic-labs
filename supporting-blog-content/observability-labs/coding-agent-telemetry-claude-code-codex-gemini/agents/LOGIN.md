# One-time logins inside the clean container (credentials stay in the `coding-agents-home` volume)

    claude                      # then /login, open the URL on your Mac, paste the code back; /exit
    codex login --device-auth   # open the URL, enter the code
    export GEMINI_API_KEY=...   # AI Studio key; or put GEMINI_API_KEY=... in ~/.gemini/.env to persist
    gemini -p "say OK"          # check

Delete everything afterwards with: docker volume rm coding-agents-home
