# GovSignal phone notifications without a Telegram bot

GovSignal can send high-impact alerts through **ntfy**. You do not need to create a Telegram bot or register an ntfy account.

## 1. Install ntfy on your phone

- Android: install the ntfy app from Google Play or F-Droid.
- iPhone: install ntfy from the App Store.
- Open the app and tap the button to add/subscribe to a topic.

Official installation and usage guide: https://docs.ntfy.sh/

## 2. Subscribe to your GovSignal topic

Create a new, unique topic name with a password manager or random-string generator (at least 24 random characters). Do not reuse an older topic name or post it publicly. Enter it in the ntfy app, then tap **Subscribe**. You can also open this link on your phone:

https://ntfy.sh/<YOUR_TOPIC>

Replace <YOUR_TOPIC> with the new topic name. The topic is not pre-created; subscribing creates it.

## 3. Add the topic to GitHub Actions

Open https://github.com/akeemimatrix-art/Govnot/settings/secrets/actions

1. Select **New repository secret**.
2. Name: `NTFY_TOPIC`
3. Value: paste the exact same topic name you subscribed to in the phone app.
4. Save the secret.

Do not put this topic in a source file or public repository setting.

## 4. What you will receive

When the collector finds a publication that AI analysis marks as investment-relevant with an impact score of at least 8/10, it sends an ntfy push notification. The message includes the headline, regulator, event classification, explanation, and official publication link.

Telegram remains an optional alternative. You can leave `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` empty.

## Privacy note

On the public ntfy.sh service, topic names are public and anyone who knows the name can subscribe or publish to it. Treat the topic name like a password: anyone who knows it can subscribe or publish. Do not send the topic name in chat, source code, or public repository files, and do not send confidential information through ntfy.sh. GovSignal alerts contain public-source headlines and links only. For stronger access control, use a private ntfy server or configure ntfy authentication.

Official ntfy guidance: https://docs.ntfy.sh/#step-1-get-the-app and https://docs.ntfy.sh/publish/
