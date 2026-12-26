import os
import re
import json
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk

# Папка, куда установлен Chromium для Playwright
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = r"C:\playwright"

from playwright.sync_api import sync_playwright

try:
    from google.oauth2 import service_account
    from google.cloud import firestore
except Exception:
    service_account = None
    firestore = None

TARGET_PRICE = 28000

BAD_WORDS = [
    "чехол", "ремень", "аккумулятор", "кабель", "линз", "накладк",
    "контроллер", "зарядк", "сумк", "кейс", "защитн", "стекл",
    "адаптер", "док-станц", "докстанц", "батаре", "восстановлен",
    "б/у", "бу ", "refurbished", "used",
]

QUERIES = [
    "Meta Quest 3S 128GB",
    "Meta Quest 3S 256GB",
]


def detect_storage(name: str):
    n = (name or "").lower().replace("ё", "е")
    m = re.search(r"(?<!\d)(128|256)(?!\d)", n)
    if m:
        return f"{m.group(1)} ГБ"
    return None


def detect_ram(name: str) -> str:
    n = (name or "").lower().replace("ё", "е")
    cleaned = re.sub(r"(?<!\d)(128|256)(?!\d)", " ", n)

    if re.search(r"(?<!\d)16\s*(gb|гб|g|г)\b|озу\s*16|ram\s*16", cleaned):
        return "16 ГБ"
    if re.search(r"(?<!\d)8\s*(gb|гб|g|г)\b|озу\s*8|ram\s*8", cleaned):
        return "8 ГБ"

    return "8 ГБ"


def is_quest_3s(name: str) -> bool:
    n = (name or "").lower().replace("ё", "е")
    if not re.search(r"quest\s*3\s*s|quest3s", n):
        return False
    if any(b in n for b in BAD_WORDS):
        return False
    return detect_storage(name) is not None


def extract_nm(card):
    nm = card.get_attribute("data-nm-id") or card.get_attribute("data-popup-nm-id")
    if nm and nm.isdigit():
        return nm
    link_el = card.query_selector('a[href*="/catalog/"]')
    if link_el:
        href = link_el.get_attribute("href") or ""
        m = re.search(r"/catalog/(\d+)", href)
        if m:
            return m.group(1)
    m = re.search(r"/catalog/(\d+)", card.inner_html() or "")
    return m.group(1) if m else None


def extract_name(card):
    for sel in [".product-card__name", ".product-card__title", 'a[href*="/catalog/"]']:
        el = card.query_selector(sel)
        if el:
            txt = (el.inner_text() or "").strip()
            if txt:
                return txt
    lines = [l.strip() for l in (card.inner_text() or "").splitlines() if l.strip()]
    for line in lines:
        low = line.lower()
        if "quest" in low or "3s" in low or "128" in low or "256" in low:
            return line
    return max(lines, key=len) if lines else ""


def extract_price(card):
    for sel in [
        "ins.price__lower-price", ".price__lower-price", ".wallet-price",
        ".price__wallet", ".price__product", ".price", "ins"
    ]:
        el = card.query_selector(sel)
        if el:
            txt = el.inner_text() or ""
            m = re.search(r"(\d[\d\s\u00a0]{2,})", txt)
            if m:
                val = int(re.sub(r"\D", "", m.group(1)))
                if 1000 <= val <= 300000:
                    return val
    text = card.inner_text() or ""
    matches = re.findall(r"(\d[\d\s\u00a0]{2,})\s*₽", text)
    vals = [int(re.sub(r"\D", "", m)) for m in matches]
    vals = [v for v in vals if 5000 <= v <= 200000]
    return min(vals) if vals else None


def scrape_wb():
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--start-minimized",
            ],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1920, "height": 1080},
            locale="ru-RU",
        )
        page = context.new_page()

        try:
            cdp = context.new_cdp_session(page)
            win = cdp.send("Browser.getWindowForTarget")
            cdp.send("Browser.setWindowBounds", {
                "windowId": win["windowId"],
                "bounds": {"windowState": "minimized"}
            })
        except Exception:
            pass

        for query in QUERIES:
            url = f"https://www.wildberries.ru/catalog/0/search.aspx?search={query.replace(' ', '+')}"
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=90000)
            except Exception:
                pass

            try:
                page.wait_for_function(
                    "() => !document.body.innerText.includes('Проверяем браузер')",
                    timeout=60000,
                )
            except Exception:
                pass

            try:
                page.wait_for_selector("article.product-card", timeout=60000)
            except Exception:
                continue

            page.wait_for_timeout(3000)
            cards = page.query_selector_all("article.product-card")

            for card in cards:
                try:
                    name = extract_name(card)
                    if not is_quest_3s(name):
                        continue
                    nm = extract_nm(card)
                    price = extract_price(card)
                    storage = detect_storage(name)
                    ram = detect_ram(name)
                    if not nm or not price or not storage:
                        continue
                    results.append({
                        "nm": str(nm),
                        "name": name,
                        "price": int(price),
                        "storage": storage,
                        "ram": ram,
                        "marketplace": "Wildberries",
                        "url": f"https://www.wildberries.ru/catalog/{nm}/detail.aspx",
                    })
                except Exception:
                    continue

        browser.close()

    by_nm = {}
    for r in results:
        nm = r["nm"]
        if nm not in by_nm or r["price"] < by_nm[nm]["price"]:
            by_nm[nm] = r
    return list(by_nm.values())


def sync_firestore(offers):
    if service_account is None or firestore is None:
        return
    key_path = Path(r"C:\quest-3s-tracker\quest-3s-main\service_account.json")
    if not key_path.exists():
        return
    try:
        creds = service_account.Credentials.from_service_account_file(str(key_path))
        db = firestore.Client(credentials=creds, project=creds.project_id)
        under = [o for o in offers if o["price"] <= TARGET_PRICE]
        db.collection("products").document("quest_3s_128gb").set({
            "name": "Meta Quest 3S 128GB / 256GB",
            "ram_gb": "8 / 16",
            "storage_gb": "128 / 256",
            "target_price": TARGET_PRICE,
            "offers": under,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }, merge=True)
    except Exception:
        pass


class QuestApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Meta Quest 3S")
        self.root.geometry("1200x720")
        self.root.minsize(1000, 580)
        self.root.configure(bg="#f3f4f6")

        self._blank_icon = tk.PhotoImage(width=1, height=1)
        self.root.iconphoto(True, self._blank_icon)

        self.is_fullscreen = False
        self.root.bind_all("<F11>", self.toggle_fullscreen)
        self.root.bind_all("<Escape>", self.exit_fullscreen)

        self.offers = []
        self.sort_desc = False
        self._busy = False

        self.filter_storage = tk.StringVar(value="Все (128 и 256 ГБ)")
        self.filter_ram = tk.StringVar(value="Все (8 и 16 ГБ)")
        self.filter_price = tk.StringVar(value="Все цены")
        self.status_var = tk.StringVar(value="Запуск…")
        self.updated_var = tk.StringVar(value="Последнее обновление: —")

        self.build_ui()
        self.root.after(500, self.start_scrape)
        self.root.after(30 * 60 * 1000, self.auto_refresh)

    def toggle_fullscreen(self, event=None):
        self.is_fullscreen = not self.is_fullscreen
        self.root.attributes("-fullscreen", self.is_fullscreen)

    def exit_fullscreen(self, event=None):
        if self.is_fullscreen:
            self.is_fullscreen = False
            self.root.attributes("-fullscreen", False)

    def build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", font=("Segoe UI", 10), rowheight=32)
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
        style.configure("TButton", font=("Segoe UI", 10))
        style.configure("TCombobox", font=("Segoe UI", 10))

        header = tk.Frame(self.root, bg="#ffffff", padx=18, pady=14)
        header.pack(fill="x")
        tk.Label(
            header,
            text="Meta Quest 3S — цены на Wildberries",
            font=("Segoe UI", 17, "bold"),
            bg="#ffffff", fg="#111827",
        ).pack(anchor="w")

        controls = tk.Frame(self.root, bg="#f3f4f6", padx=18, pady=12)
        controls.pack(fill="x")

        tk.Label(controls, text="ПЗУ:", bg="#f3f4f6", font=("Segoe UI", 10)).pack(side="left")
        cb_storage = ttk.Combobox(
            controls, textvariable=self.filter_storage, state="readonly",
            values=["Все (128 и 256 ГБ)", "128 ГБ", "256 ГБ"], width=19
        )
        cb_storage.pack(side="left", padx=(6, 14))
        cb_storage.bind("<<ComboboxSelected>>", lambda e: self.render())

        tk.Label(controls, text="ОЗУ:", bg="#f3f4f6", font=("Segoe UI", 10)).pack(side="left")
        cb_ram = ttk.Combobox(
            controls, textvariable=self.filter_ram, state="readonly",
            values=["Все (8 и 16 ГБ)", "8 ГБ", "16 ГБ"], width=16
        )
        cb_ram.pack(side="left", padx=(6, 14))
        cb_ram.bind("<<ComboboxSelected>>", lambda e: self.render())

        tk.Label(controls, text="Цена:", bg="#f3f4f6", font=("Segoe UI", 10)).pack(side="left")
        cb_price = ttk.Combobox(
            controls, textvariable=self.filter_price, state="readonly",
            values=["Все цены", "Только до 28 000 ₽"], width=18
        )
        cb_price.pack(side="left", padx=(6, 14))
        cb_price.bind("<<ComboboxSelected>>", lambda e: self.render())

        tk.Label(controls, text="Сортировка:", bg="#f3f4f6", font=("Segoe UI", 10)).pack(side="left")
        self.sort_box = ttk.Combobox(
            controls, state="readonly",
            values=["Сначала дешёвые", "Сначала дорогие"], width=18
        )
        self.sort_box.current(0)
        self.sort_box.pack(side="left", padx=(6, 14))
        self.sort_box.bind("<<ComboboxSelected>>", self.on_sort_change)

        self.btn_refresh = ttk.Button(controls, text="Обновить сейчас", command=self.start_scrape)
        self.btn_refresh.pack(side="right")

        table_frame = tk.Frame(self.root, bg="#ffffff", padx=18, pady=10)
        table_frame.pack(fill="both", expand=True, padx=18, pady=(0, 10))

        cols = ("storage", "ram", "price", "name", "nm", "marketplace")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", selectmode="browse")
        headings = {
            "storage": ("ПЗУ", 110),
            "ram": ("ОЗУ", 90),
            "price": ("Цена, ₽", 120),
            "name": ("Название", 500),
            "nm": ("Артикул", 110),
            "marketplace": ("Маркетплейс", 110),
        }
        for c, (text, width) in headings.items():
            self.tree.heading(c, text=text, command=lambda col=c: self.on_header_click(col))
            self.tree.column(c, width=width, anchor="center" if c != "name" else "w")

        self.tree.tag_configure("cheap", background="#e8f7ee", foreground="#14532d")
        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", self.open_selected)

        bottom = tk.Frame(self.root, bg="#e5e7eb", padx=18, pady=8)
        bottom.pack(fill="x")
        tk.Label(bottom, textvariable=self.status_var, bg="#e5e7eb", font=("Segoe UI", 10)).pack(side="left")
        tk.Label(bottom, textvariable=self.updated_var, bg="#e5e7eb", font=("Segoe UI", 10), fg="#374151").pack(side="right")

    def on_sort_change(self, event=None):
        self.sort_desc = (self.sort_box.get() == "Сначала дорогие")
        self.render()

    def on_header_click(self, col):
        if col == "price":
            self.sort_desc = not self.sort_desc
            self.sort_box.current(1 if self.sort_desc else 0)
            self.render()

    def open_selected(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        visible = self.get_visible_offers()
        if 0 <= idx < len(visible):
            webbrowser.open(visible[idx]["url"])

    def get_visible_offers(self):
        items = list(self.offers)

        st = self.filter_storage.get()
        if st == "128 ГБ":
            items = [o for o in items if o["storage"] == "128 ГБ"]
        elif st == "256 ГБ":
            items = [o for o in items if o["storage"] == "256 ГБ"]

        ram = self.filter_ram.get()
        if ram == "8 ГБ":
            items = [o for o in items if o["ram"] == "8 ГБ"]
        elif ram == "16 ГБ":
            items = [o for o in items if o["ram"] == "16 ГБ"]

        if self.filter_price.get() == "Только до 28 000 ₽":
            items = [o for o in items if o["price"] <= TARGET_PRICE]

        items.sort(key=lambda x: x["price"], reverse=self.sort_desc)
        return items

    def render(self):
        for row in self.tree.get_children():
            self.tree.delete(row)

        visible = self.get_visible_offers()
        for o in visible:
            tag = ("cheap",) if o["price"] <= TARGET_PRICE else ()
            self.tree.insert(
                "", "end",
                values=(
                    o["storage"],
                    o["ram"],
                    f'{o["price"]:,}'.replace(",", " "),
                    o["name"],
                    o["nm"],
                    o["marketplace"],
                ),
                tags=tag,
            )

        if visible:
            self.status_var.set(f"Показано: {len(visible)} из {len(self.offers)}")
        else:
            self.status_var.set("Под фильтр ничего не попало")

    def auto_refresh(self):
        self.start_scrape()
        self.root.after(30 * 60 * 1000, self.auto_refresh)

    def start_scrape(self):
        if self._busy:
            return
        self._busy = True
        self.btn_refresh.config(state="disabled")
        self.status_var.set("Проверяю Wildberries…")
        threading.Thread(target=self.worker_scrape, daemon=True).start()

    def worker_scrape(self):
        try:
            offers = scrape_wb()
            sync_firestore(offers)
            self.root.after(0, lambda: self.on_scrape_done(offers, None))
        except Exception as e:
            self.root.after(0, lambda: self.on_scrape_done([], e))

    def on_scrape_done(self, offers, error):
        self._busy = False
        self.btn_refresh.config(state="normal")
        if error:
            self.status_var.set(f"Ошибка: {error}")
            return
        self.offers = offers
        from datetime import datetime
        self.updated_var.set(f"Последнее обновление: {datetime.now().strftime('%H:%M:%S')}")
        self.render()


if __name__ == "__main__":
    root = tk.Tk()
    QuestApp(root)
    root.mainloop()