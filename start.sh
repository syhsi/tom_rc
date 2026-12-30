#!/bin/sh
# Termux / Linux: বট বন্ধ হয়ে গেলে নিজে থেকে আবার চালু হবে (থামাতে Ctrl+C)
cd "$(dirname "$0")" || exit 1
command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock
trap 'exit 0' INT TERM
while true; do
    python bot.py || python3 bot.py
    echo "5 সেকেন্ড পর আবার চালু হবে..."
    sleep 5
done
