# Security policy

- Never commit `.env`, Supabase service-role keys, Gemini API keys, or Telegram bot tokens.
- Only the Supabase anon/public key may be used by the browser dashboard; it is restricted to read-only RLS policies.
- The collection worker uses the service-role key only in GitHub Actions secrets.
- Report security issues privately to the repository owner rather than opening a public issue containing credentials or exploit details.
