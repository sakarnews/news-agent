"""Изпраща по имейл задачите, възложени на колеги от редакционния панел.

Чете sync/zadachi-i-temi.json от клона tablo-danni (подава се като папка),
праща писмо за всяка нова възложена задача и напомняне в деня преди срока.
Изпратеното се помни в sync/izprateni.json в същата папка, за да няма повторения.

Нужни тайни параметри (GitHub → Settings → Secrets → Actions):
  GMAIL_USER          – пощата, от която се изпраща (напр. sakarnews@gmail.com)
  GMAIL_APP_PASSWORD  – „парола за приложения“ от Google акаунта (16 знака)
  TEAM_EMAILS         – JSON: {"Иван": "...", "Наташа": "...", "Михаела": "...", "Ива": "..."}
Имейлите на колегите стоят само в тайните параметри, никога в репото.
"""
import json
import os
import smtplib
import sys
import time
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from html import escape
from zoneinfo import ZoneInfo

PANEL = "https://sakarnews.github.io/news-agent/"
TZ = ZoneInfo("Europe/Sofia")
MAX_AGE_DAYS = 14  # по-стари възлагания не се изпращат (напр. при първо пускане)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def fmt_date(d):
    try:
        return datetime.strptime(d, "%Y-%m-%d").strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def build(task, name, reminder):
    title = task.get("t", "").removeprefix("Тема: ")
    due = fmt_date(task.get("due"))
    if reminder:
        subject = f"Напомняне: утре е срокът – {title}"[:180]
        intro = f"Здравей, {name}! Напомням ти, че утре ({due}) е срокът за тази задача:"
    else:
        subject = f"Нова задача: {title}"[:180]
        intro = f"Здравей, {name}! В редакционния панел ти беше възложена нова задача:"
    rows = [("Задача", title)]
    if task.get("src"):
        rows.append(("Източник", task["src"]))
    if task.get("sum"):
        rows.append(("Резюме", task["sum"]))
    rows.append(("Срок", due or "не е посочен"))
    text = intro + "\n\n" + "\n".join(f"{k}: {v}" for k, v in rows)
    if task.get("url"):
        text += f"\nЛинк: {task['url']}"
    text += f"\n\nРедакционен панел: {PANEL}\n\nПоздрави,\nРедакционният панел на Сакарнюз"
    html_rows = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;color:#6b6b6b;vertical-align:top">{escape(k)}</td>'
        f'<td style="padding:4px 0">{escape(v)}</td></tr>' for k, v in rows)
    link = (f'<p><a href="{escape(task["url"])}" style="color:#c15f3c;font-weight:bold">Отвори източника</a></p>'
            if task.get("url", "").startswith("http") else "")
    html = (f'<div style="font-family:Arial,sans-serif;font-size:15px;line-height:1.5;color:#222">'
            f"<p>{escape(intro)}</p><table>{html_rows}</table>{link}"
            f'<p><a href="{PANEL}">Към редакционния панел</a></p>'
            f'<p style="color:#6b6b6b">Поздрави,<br>Редакционният панел на Сакарнюз</p></div>')
    return subject, text, html


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else "sync"
    user = os.environ.get("GMAIL_USER", "").strip()
    pwd = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    try:
        team = json.loads(os.environ.get("TEAM_EMAILS") or "{}")
    except ValueError:
        print("TEAM_EMAILS не е валиден JSON")
        return 1
    if not (user and pwd and team):
        print("Липсват GMAIL_USER, GMAIL_APP_PASSWORD или TEAM_EMAILS – нищо не е изпратено.")
        return 0

    tasks = load(os.path.join(folder, "zadachi-i-temi.json"), {}).get("tasks", {})
    sent_path = os.path.join(folder, "izprateni.json")
    sent = load(sent_path, {})
    now = time.time() * 1000
    tomorrow = (datetime.now(TZ) + timedelta(days=1)).strftime("%Y-%m-%d")

    jobs = []
    for tid, t in tasks.items():
        who = t.get("who")
        if not who or t.get("x") or t.get("d"):
            continue
        if who not in team:
            print(f"Няма имейл за {who} – пропускам")
            continue
        if tid not in sent and now - (t.get("c") or t.get("ts") or 0) < MAX_AGE_DAYS * 864e5:
            jobs.append((tid, t, who, False))
        elif t.get("due") == tomorrow and f"{tid}:r" not in sent and sent.get(tid, {}).get("due") != tomorrow:
            # напомняне; ако задачата е възложена днес със срок утре, второ писмо не се праща
            jobs.append((tid, t, who, True))

    if not jobs:
        print("Няма нови задачи за изпращане.")
        return 0

    n = 0
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(user, pwd)
        for tid, t, who, rem in jobs:
            subject, text, html = build(t, who, rem)
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = formataddr(("Редакционен панел Сакарнюз", user))
            msg["To"] = team[who]
            msg["Reply-To"] = user
            msg.attach(MIMEText(text, "plain", "utf-8"))
            msg.attach(MIMEText(html, "html", "utf-8"))
            try:
                smtp.sendmail(user, [team[who]], msg.as_string())
            except smtplib.SMTPException as e:
                print(f"Грешка при изпращане до {who}: {e}")
                continue
            sent[f"{tid}:r" if rem else tid] = {"who": who, "at": datetime.now(TZ).isoformat(timespec="minutes"),
                                                 "due": t.get("due", "")}
            n += 1
            print(("Изпратено напомняне" if rem else "Изпратена задача") + f" на {who}")

    # стари записи (над 60 дни) се чистят
    cut = (datetime.now(TZ) - timedelta(days=60)).isoformat()
    sent = {k: v for k, v in sent.items() if v.get("at", "") >= cut}
    with open(sent_path, "w", encoding="utf-8") as f:
        json.dump(sent, f, ensure_ascii=False, indent=1)
    print(f"Изпратени писма: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
