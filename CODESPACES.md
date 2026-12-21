# Run GovSignal in GitHub Codespaces

1. Open the repository and select **Code → Codespaces → Create codespace on main**.
2. In the Codespaces terminal, run:

   ```bash
   bash scripts/start-preview.sh
   ```

3. GitHub forwards port **8000**. Open the forwarded `8000` port from the **Ports** tab to view the dashboard.

The command builds the static dashboard into `dist/` and serves it on `0.0.0.0:8000`. Stop the preview with `Ctrl+C`.

The preview only serves the dashboard. Live intelligence data requires the Supabase public URL and anon key in the build environment, while ingestion and AI analysis require the GitHub Actions secrets listed in `README.md`.
