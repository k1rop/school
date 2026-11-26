#!/bin/bash
cd "$(dirname "$0")"
if [ ! -d venv ]; then
  python3 -m venv venv || { echo "Нужен Python 3: https://www.python.org/downloads/"; read; exit 1; }
fi
source venv/bin/activate
pip install -q -r requirements.txt
export BOT_TOKEN=9070550942:AAHJ5yEZWirviuP18kvdoXmLhzAwGcm-h64
echo "Бот запущен. Не закрывай это окно."
caffeinate -i python bot.py
