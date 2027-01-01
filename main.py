#!/usr/bin/env python3
"""UPS Monitor: NUT status dashboard and Telegram alerts, standard library only."""

import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "0.0.0.0"
PORT = 8095
UPS_NAME = "ippon@localhost"
POLL_INTERVAL_SECONDS = 3
POWER_REPEAT_INTERVAL_SECONDS = 5 * 60
LB_REPEAT_INTERVAL_SECONDS = 5 * 60
CONFIG_FILE = Path(__file__).resolve().with_name("telegram_config.json")

state_lock = threading.Lock()
last_ups_data = {}
last_ob_notification = None
last_lb_notification = None
fsd_active = False
previous_ups_status = None
monitor_stop = threading.Event()


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>UPS Monitor</title>
<style>
*{box-sizing:border-box}
body{font-family:Arial,sans-serif;background:#101820;color:#f0f3f5;margin:0;padding:25px}
.container{max-width:900px;margin:auto}
h1{margin-bottom:5px}
.subtitle,.muted{color:#aab5bf}
.status{padding:15px;border-radius:10px;margin:22px 0;background:#263746;font-size:19px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px}
.card,.settings{background:#1d2b36;padding:19px;border-radius:12px}
.label{color:#aab5bf;font-size:14px}
.value{font-size:27px;font-weight:bold;margin-top:12px}
.settings{margin-top:22px}
input{width:100%;padding:12px;margin:7px 0 14px;border:1px solid #536575;border-radius:7px;background:#101820;color:white;font-size:15px}
button{padding:11px 16px;margin:4px 5px 4px 0;border:0;border-radius:7px;background:#2879b9;color:white;cursor:pointer;font-size:14px}
button.secondary{background:#405361}
button:disabled{opacity:.6;cursor:wait}
.message{margin-top:12px;min-height:20px;color:#aab5bf}
.footer{color:#87949e;margin-top:22px;font-size:13px}
</style>
</head>
<body>
<div class="container">
<h1>UPS Monitor</h1>
<div class="subtitle">Ippon Back Basic 650 · NUT</div>
<div class="status" id="status">Получение данных...</div>
<div class="grid">
  <div class="card"><div class="label">Напряжение батареи</div><div class="value" id="battery">—</div></div>
  <div class="card"><div class="label">Нагрузка</div><div class="value" id="load">—</div></div>
  <div class="card"><div class="label">Входное напряжение</div><div class="value" id="input">—</div></div>
  <div class="card"><div class="label">Выходное напряжение</div><div class="value" id="output">—</div></div>
  <div class="card"><div class="label">Частота сети</div><div class="value" id="frequency">—</div></div>
  <div class="card"><div class="label">Температура ИБП</div><div class="value" id="temperature">—</div></div>
</div>
<section class="settings">
<h2>Telegram-уведомления</h2>
<p class="muted">Запуск: уведомление при старте программы. OB: сразу при переходе на батарею, затем каждые 5 минут, пока активен OB и нет FSD. LB: сразу и далее каждые 5 минут, пока активен (если нет одновременного FSD). FSD: отдельное аварийное сообщение при появлении FSD. OL: уведомление о восстановлении питания при переходе OB → OL. Все сообщения отправляются обоим получателям.</p>
<label for="token">Токен Telegram-бота</label>
<input id="token" type="password" autocomplete="new-password" placeholder="Введите токен бота">
<label for="chat_id_1">ID чата — первый получатель</label>
<input id="chat_id_1" type="text" placeholder="Telegram ID первого получателя">
<label for="chat_id_2">ID чата — второй получатель</label>
<input id="chat_id_2" type="text" placeholder="Telegram ID второго получателя">
<button id="saveButton" onclick="saveSettings()">Сохранить настройки</button>
<button class="secondary" id="testButton" onclick="testTelegram()">Отправить тестовое сообщение обоим</button>
<div class="message" id="telegramMessage"></div>
<div class="muted" id="configState"></div>
</section>
<div class="footer" id="updated">Ожидание данных...</div>
</div>
<script>
function show(id,value,unit=""){document.getElementById(id).textContent=value!==null&&value!==undefined?value+unit:"Нет данных";}
async function update(){
 try{
  const response=await fetch("/api/ups");const data=await response.json();
  if(!data.connected){const e=document.getElementById("status");e.textContent="Нет связи с ИБП: "+(data.error||"неизвестная ошибка");e.style.background="#713b3b";return;}
  const states=data.status.split(" ");let message=data.status;
  if(states.includes("FSD"))message="КРИТИЧЕСКАЯ АВАРИЯ ЭЛЕКТРОПИТАНИЯ · FSD";
  else if(states.includes("LB"))message="НИЗКИЙ ЗАРЯД АККУМУЛЯТОРА · LB";
  else if(states.includes("OB"))message="РАБОТА ОТ АККУМУЛЯТОРА · OB";
  else if(states.includes("OL"))message="ПИТАНИЕ ОТ СЕТИ · OL";
  const e=document.getElementById("status");e.textContent=message;
  e.style.background=(states.includes("LB")||states.includes("FSD"))?"#713b3b":(states.includes("OB")?"#76551d":"#245c40");
  show("battery",data.battery_voltage," В");show("load",data.load," %");show("input",data.input_voltage," В");show("output",data.output_voltage," В");show("frequency",data.frequency," Гц");show("temperature",data.temperature," °C");
  document.getElementById("updated").textContent="Обновлено: "+new Date(data.updated).toLocaleTimeString();
 }catch(error){document.getElementById("status").textContent="Ошибка получения данных: "+error;}
}
async function loadSettingsStatus(){
 try{
  const r=await fetch("/api/telegram-settings");const d=await r.json();
  document.getElementById("configState").textContent=d.configured?"Настройки сохранены для двух получателей. Токен скрыт.":"Telegram ещё не настроен.";
  if(d.chat_id_1)document.getElementById("chat_id_1").placeholder="Сохранённый ID: "+d.chat_id_1;
  if(d.chat_id_2)document.getElementById("chat_id_2").placeholder="Сохранённый ID: "+d.chat_id_2;
 }catch(error){document.getElementById("configState").textContent="Не удалось получить состояние настроек.";}
}
async function saveSettings(){
 const token=document.getElementById("token").value.trim();
 const chat_id_1=document.getElementById("chat_id_1").value.trim();
 const chat_id_2=document.getElementById("chat_id_2").value.trim();
 const message=document.getElementById("telegramMessage");const button=document.getElementById("saveButton");
 if(!token||!chat_id_1||!chat_id_2){message.textContent="Введите токен и оба ID чатов.";return;}
 button.disabled=true;message.textContent="Сохранение...";
 try{
  const r=await fetch("/api/telegram-settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({token,chat_id_1,chat_id_2})});
  const d=await r.json();if(!r.ok)throw new Error(d.error||"Ошибка сохранения");
  message.textContent=d.message;document.getElementById("token").value="";await loadSettingsStatus();
 }catch(error){message.textContent="Ошибка: "+error.message;}finally{button.disabled=false;}
}
async function testTelegram(){
 const message=document.getElementById("telegramMessage");const button=document.getElementById("testButton");
 button.disabled=true;message.textContent="Отправка тестового сообщения обоим...";
 try{
  const r=await fetch("/api/telegram-test",{method:"POST"});const d=await r.json();if(!r.ok)throw new Error(d.error||"Ошибка Telegram");
  message.textContent=d.message;
 }catch(error){message.textContent="Ошибка: "+error.message;}finally{button.disabled=false;}
}
update();loadSettingsStatus();setInterval(update,3000);
</script>
</body>
</html>
"""


def load_config():
    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as file:
            config = json.load(file)
        return {
            "token": str(config.get("token", "")),
            "chat_id_1": str(config.get("chat_id_1", "")),
            "chat_id_2": str(config.get("chat_id_2", "")),
        }
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"token": "", "chat_id_1": "", "chat_id_2": ""}


def save_config(config):
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix="telegram_config_", suffix=".tmp", dir=CONFIG_FILE.parent
    )
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(config, file, ensure_ascii=False)
        os.replace(temp_name, CONFIG_FILE)
        os.chmod(CONFIG_FILE, 0o600)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def read_ups():
    result = subprocess.run(
        ["upsc", UPS_NAME],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "NUT unavailable")

    data = {}
    for line in result.stdout.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            data[key.strip()] = value.strip()
    return data


def send_telegram_message(token, chat_id, message):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": message}
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("description", "Telegram API error"))


def send_to_recipients(message):
    config = load_config()
    token = config["token"]
    recipients = []
    for chat_id in (config["chat_id_1"], config["chat_id_2"]):
        chat_id = chat_id.strip()
        if chat_id and chat_id not in recipients:
            recipients.append(chat_id)

    if not token or not recipients:
        print("Telegram is not configured; notification was not sent.")
        return

    for chat_id in recipients:
        try:
            send_telegram_message(token, chat_id, message)
            print(f"Telegram notification sent to chat {chat_id}.")
        except Exception as error:
            print(f"Telegram notification failed for chat {chat_id}: {error}")


def format_details(data):
    return (
        f"ИБП: {UPS_NAME}\n"
        f"Напряжение батареи: {data.get('battery.voltage', 'нет данных')} В\n"
        f"Нагрузка: {data.get('ups.load', 'нет данных')}%\n"
        f"Входное напряжение: {data.get('input.voltage', 'нет данных')} В\n"
        f"Выходное напряжение: {data.get('output.voltage', 'нет данных')} В\n"
        f"Статус NUT: {data.get('ups.status', 'нет данных')}"
    )


def process_ups_status(data):
    global last_ob_notification, last_lb_notification, fsd_active, previous_ups_status

    statuses = set(data.get("ups.status", "").split())
    lb_now = "LB" in statuses
    fsd_now = "FSD" in statuses
    ob_now = "OB" in statuses
    ol_now = "OL" in statuses
    now = time.monotonic()

    with state_lock:
        fsd_started = fsd_now and not fsd_active
        fsd_active = fsd_now

        if not ob_now:
            last_ob_notification = None
            send_power_lost = False
        elif last_ob_notification is None:
            last_ob_notification = now
            send_power_lost = not fsd_now
        elif (
            now - last_ob_notification >= POWER_REPEAT_INTERVAL_SECONDS
            and not fsd_now
        ):
            last_ob_notification = now
            send_power_lost = True
        else:
            send_power_lost = False

        power_restored = (
            ol_now
            and previous_ups_status is not None
            and "OB" in previous_ups_status
        )
        previous_ups_status = statuses

        if not lb_now:
            last_lb_notification = None
            send_lb = False
        elif last_lb_notification is None:
            last_lb_notification = now
            send_lb = not fsd_now
        elif now - last_lb_notification >= LB_REPEAT_INTERVAL_SECONDS:
            last_lb_notification = now
            send_lb = True
        else:
            send_lb = False

    details = format_details(data)
    if fsd_started:
        send_to_recipients(
            "🚨 АВАРИЯ ЭЛЕКТРОПИТАНИЯ!\n"
            "ИБП сообщил FSD — NUT инициировал принудительное завершение "
            "работы серверов.\n\n"
            f"{details}\n\n"
            "Проверьте состояние серверов и электропитания."
        )

    if send_power_lost:
        send_to_recipients(
            "⚠️ ЭЛЕКТРОПИТАНИЕ ОТКЛЮЧЕНО\n\n"
            "ИБП работает от аккумулятора.\n\n"
            f"{details}\n\n"
            "Проверьте электроснабжение."
        )

    if power_restored:
        send_to_recipients(
            "✅ ЭЛЕКТРОПИТАНИЕ ВОССТАНОВЛЕНО\n\n"
            "ИБП перешёл с питания от аккумулятора на питание от сети.\n\n"
            f"{details}"
        )

    if send_lb:
        send_to_recipients(
            "⚠️ НИЗКИЙ ЗАРЯД АККУМУЛЯТОРА (LB)\n\n"
            f"{details}\n\n"
            "Статус LB остаётся активным. Это периодическое напоминание."
        )


def monitor_loop():
    global last_ups_data
    while not monitor_stop.is_set():
        try:
            data = read_ups()
            with state_lock:
                last_ups_data = data
            process_ups_status(data)
        except Exception as error:
            print(f"UPS monitoring error: {error}", flush=True)
        monitor_stop.wait(POLL_INTERVAL_SECONDS)


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "UPSMonitor/1.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}", flush=True)

    def send_json(self, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Некорректный Content-Length")
        if length < 1 or length > 16384:
            raise ValueError("Некорректный размер запроса")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        if self.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/api/ups":
            with state_lock:
                data = dict(last_ups_data)
            if not data:
                self.send_json(200, {
                    "connected": False,
                    "error": "Ожидание данных NUT",
                })
                return
            self.send_json(200, {
                "connected": True,
                "updated": datetime.now().astimezone().isoformat(),
                "status": data.get("ups.status", "UNKNOWN"),
                "battery_voltage": data.get("battery.voltage"),
                "input_voltage": data.get("input.voltage"),
                "output_voltage": data.get("output.voltage"),
                "load": data.get("ups.load"),
                "frequency": data.get("input.frequency"),
                "temperature": data.get("ups.temperature"),
            })
            return

        if self.path == "/api/telegram-settings":
            config = load_config()
            self.send_json(200, {
                "configured": bool(
                    config["token"] and config["chat_id_1"] and config["chat_id_2"]
                ),
                "chat_id_1": config["chat_id_1"],
                "chat_id_2": config["chat_id_2"],
            })
            return

        self.send_json(404, {"error": "Страница не найдена"})

    def do_POST(self):
        if self.path == "/api/telegram-settings":
            try:
                payload = self.read_json_body()
                token = str(payload.get("token", "")).strip()
                chat_id_1 = str(payload.get("chat_id_1", "")).strip()
                chat_id_2 = str(payload.get("chat_id_2", "")).strip()
                if not token or not chat_id_1 or not chat_id_2:
                    self.send_json(400, {"error": "Заполните токен и оба ID чатов."})
                    return
                save_config({
                    "token": token,
                    "chat_id_1": chat_id_1,
                    "chat_id_2": chat_id_2,
                })
                self.send_json(200, {
                    "ok": True,
                    "message": "Настройки сохранены для двух получателей.",
                })
            except (ValueError, json.JSONDecodeError) as error:
                self.send_json(400, {"error": str(error)})
            except OSError as error:
                self.send_json(500, {"error": f"Не удалось сохранить настройки: {error}"})
            return

        if self.path == "/api/telegram-test":
            config = load_config()
            if not config["token"] or not config["chat_id_1"] or not config["chat_id_2"]:
                self.send_json(400, {"error": "Сначала сохраните токен и оба ID чатов."})
                return
            recipients = [config["chat_id_1"], config["chat_id_2"]]
            outcomes = []
            for chat_id in dict.fromkeys(recipients):
                try:
                    send_telegram_message(
                        config["token"],
                        chat_id,
                        "✅ Проверка связи: UPS Monitor отправляет сообщения в Telegram.",
                    )
                    outcomes.append({"chat_id": chat_id, "ok": True})
                except Exception as error:
                    outcomes.append({"chat_id": chat_id, "ok": False, "error": str(error)})
            all_ok = all(item["ok"] for item in outcomes)
            self.send_json(200 if all_ok else 502, {
                "ok": all_ok,
                "message": (
                    "Тестовое сообщение отправлено обоим получателям."
                    if all_ok else "Не удалось отправить сообщение одному или обоим получателям."
                ),
                "results": outcomes,
            })
            return

        self.send_json(404, {"error": "Страница не найдена"})


def main():
    monitor_thread = threading.Thread(
        target=monitor_loop, name="ups-monitor", daemon=True
    )
    monitor_thread.start()

    server = ThreadingHTTPServer((HOST, PORT), RequestHandler)
    print(f"UPS Monitor запущен: http://{HOST}:{PORT}", flush=True)
    print(f"Источник NUT: {UPS_NAME}", flush=True)

    try:
        # Дожидаемся первых данных NUT, чтобы приложить их к стартовому сообщению.
        data = {}
        for _ in range(10):
            with state_lock:
                data = dict(last_ups_data)
            if data:
                break
            time.sleep(0.5)

        if data:
            send_to_recipients(
                "🟢 UPS Monitor запущен\n\n"
                "Мониторинг ИБП активирован.\n\n"
                f"{format_details(data)}"
            )
        else:
            send_to_recipients(
                "🟢 UPS Monitor запущен\n\n"
                "Мониторинг активирован, но данные ИБП пока недоступны."
            )

        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка UPS Monitor...", flush=True)
    finally:
        monitor_stop.set()
        server.server_close()
        monitor_thread.join(timeout=5)


if __name__ == "__main__":
    main()
