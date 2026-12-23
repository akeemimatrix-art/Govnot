# GovSignal Android app

GovSignal uses Capacitor to package the existing mobile dashboard as an Android application.

## Build an APK

The **GovSignal Android APK** GitHub Actions workflow runs when Android-relevant app files change, and can also be started manually:

1. Open the repository's **Actions** tab.
2. Select **GovSignal Android APK**.
3. Select **Run workflow** if a build has not started automatically.
4. Open the completed run and download the `govsignal-android-apk` artifact.
5. Extract the ZIP and install `GovSignal-Android-debug.apk` on the Android device.

The workflow packages the built dashboard and copies the public client configuration from the live Render site. An optional GitHub Actions secret named `NEXT_PUBLIC_SUPABASE_ANON_KEY` can be used instead. The Supabase anon key is a public client credential; the service-role key and Gemini API key are never included in the Android app.

## APK type

The workflow produces a debug-signed APK for direct installation and testing. It is not a Play Store release build. A separately signed release build should be prepared before public Play Store distribution.

The app requires internet access to load the live intelligence feed. Its dashboard interface is bundled into the APK.
