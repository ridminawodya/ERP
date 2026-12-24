"""Browser end-to-end test: a new user creates a company and runs the whole business cycle in the real UI.

    pip install playwright && python -m playwright install chromium
    python e2e/browser_journey.py                      # against http://localhost:8080 (docker compose up)
    E2E_BASE=http://localhost:5173 python e2e/browser_journey.py   # against the Vite dev server

Screenshots of every step are written to E2E_SHOTS (default: e2e-shots/). Exits non-zero on any failure,
page error, server error, or unexpected browser console error.
"""
import os
import re
import sys
import uuid

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("E2E_BASE", "http://localhost:8080").rstrip("/")
SHOTS = os.environ.get("E2E_SHOTS", "e2e-shots")
os.makedirs(SHOTS, exist_ok=True)
# A fresh company every run, so the test can be repeated on the same database.
# Set E2E_COMPANY="Acme Trading" to choose the name (handy for presentable screenshots).
COMPANY = os.environ.get("E2E_COMPANY") or f"Launch {uuid.uuid4().hex[:6]}"
SLUG = re.sub(r"-+$", "", re.sub(r"[^a-z0-9]+", "-", COMPANY.lower()).strip("-")[:40])
EMAIL, PASSWORD = "demo@example.com", "CorrectHorse-42"
problems = []

with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-sandbox"])
    page = browser.new_context(viewport={"width": 1366, "height": 860}).new_page()
    page.on("console", lambda m: problems.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    page.on("response", lambda r: problems.append(f"HTTP {r.status} {r.url}") if r.status >= 500 else None)
    def shot(name, full=False):
        for _ in range(5):                            # click-to-dismiss, so screenshots are clean
            if page.locator(".toast").count() == 0:
                break
            page.locator(".toast").first.click()
        page.screenshot(path=f"{SHOTS}/{name}.png", full_page=full)
    step = lambda msg: print(f"  ok  {msg}")

    # ---- sign-up and first look
    page.goto(BASE + "/")
    expect(page).to_have_url(re.compile(r"/login")); shot("01-login"); step("unauthenticated visit redirects to /login")
    page.get_by_role("button", name="Create a company").click()
    page.get_by_label("Company name").fill(COMPANY)
    expect(page.get_by_label("Company short name")).to_have_value(SLUG); step("short name is derived from the company name")
    page.get_by_label("Your name").fill("Demo User")
    page.get_by_label("Email").fill(EMAIL)
    page.get_by_label("Password").fill(PASSWORD)
    shot("02-register")
    page.get_by_role("button", name="Create company").click()
    expect(page.get_by_role("heading", name="Dashboard")).to_be_visible(); step("company created and signed in")
    shot("03-dashboard-empty")

    # ---- inventory: warehouse + product
    page.get_by_role("link", name="Inventory", exact=True).click()
    page.get_by_role("button", name="New warehouse").click()
    page.get_by_role("dialog").get_by_role("button", name="Create warehouse").click()
    expect(page.get_by_role("dialog")).to_be_hidden()
    page.get_by_role("button", name="New product").click()
    d = page.get_by_role("dialog")
    d.get_by_label("SKU").fill("WIDGET-1"); d.get_by_label("Name").fill("Blue Widget")
    d.get_by_label("Sale price").fill("25"); d.get_by_label("Standard cost").fill("10"); d.get_by_label("Reorder level").fill("20")
    shot("04-new-product")
    d.get_by_role("button", name="Create product").click()
    expect(page.get_by_role("cell", name="WIDGET-1")).to_be_visible(); step("warehouse and product created")

    # ---- purchasing: supplier, PO, approve, receive
    page.get_by_role("link", name="Purchasing", exact=True).click()
    page.get_by_role("link", name="New purchase order").click()
    page.get_by_role("button", name="New", exact=True).click()
    d = page.get_by_role("dialog")
    d.get_by_label("Code").fill("STEEL"); d.get_by_label("Name").fill("Steel Supplier Ltd")
    d.get_by_role("button", name="Create supplier").click()
    page.get_by_label("Product for line 1").select_option(label="WIDGET-1 - Blue Widget")
    page.get_by_label("Quantity for line 1").fill("100")
    shot("05-new-po")
    page.get_by_role("button", name="Create purchase order").click()
    expect(page.get_by_role("heading", name=re.compile(r"PO-\d{4}-00001"))).to_be_visible(); step("purchase order created")
    page.get_by_role("button", name="Approve").click()
    expect(page.get_by_text("Approved", exact=True).first).to_be_visible()
    page.get_by_role("button", name="Receive goods").click()
    d = page.get_by_role("dialog")
    d.get_by_label("Into warehouse").select_option(label="MAIN - Main warehouse")
    shot("06-receive-dialog")
    d.get_by_role("button", name="Receive goods").click()
    expect(page.get_by_text("Received", exact=True).first).to_be_visible(); step("PO approved and goods received (stock + ledger in one step)")
    shot("07-po-received")

    # ---- sales: customer, order, confirm, ship, invoice, pay
    page.get_by_role("link", name="Sales", exact=True).click()
    page.get_by_role("link", name="New sales order").click()
    page.get_by_role("button", name="New", exact=True).first.click()
    d = page.get_by_role("dialog")
    d.get_by_label("Code").fill("BIGCO"); d.get_by_label("Name").fill("Big Customer Inc")
    d.get_by_role("button", name="Create customer").click()
    page.get_by_label("Ship from warehouse").select_option(label="MAIN - Main warehouse")
    page.get_by_label("Product for line 1").select_option(label="WIDGET-1 - Blue Widget")
    page.get_by_label("Quantity for line 1").fill("40")
    page.get_by_label("Discount for line 1").fill("10")
    page.get_by_label("Tax for line 1").fill("15")
    expect(page.get_by_text("1,035.00").first).to_be_visible(); step("live total estimate shows 1,035.00")
    shot("08-new-sales-order")
    page.get_by_role("button", name="Create order").click()
    expect(page.get_by_role("heading", name=re.compile(r"SO-\d{4}-00001"))).to_be_visible()
    page.get_by_role("button", name="Confirm order").click()
    expect(page.get_by_text("Confirmed", exact=True).first).to_be_visible(); step("order confirmed (stock reserved)")
    shot("09-so-confirmed")
    page.get_by_role("button", name="Ship goods").click()
    shot("10-ship-dialog")
    page.get_by_role("dialog").get_by_role("button", name="Ship", exact=True).click()
    expect(page.get_by_text("Shipped", exact=True).first).to_be_visible(); step("goods shipped")
    page.get_by_role("button", name="Create invoice").click()
    expect(page.get_by_role("heading", name=re.compile(r"INV-\d{4}-00001"))).to_be_visible(); step("invoice issued")
    shot("11-invoice")
    page.get_by_role("button", name="Record payment").click()
    shot("12-payment-dialog")
    page.get_by_role("dialog").get_by_role("button", name="Record payment").click()
    expect(page.get_by_text("Paid", exact=True).first).to_be_visible(); step("invoice paid in full")
    shot("13-invoice-paid")

    # ---- a refusal the user should understand
    page.get_by_role("link", name="Sales", exact=True).click()
    page.get_by_role("link", name="New sales order").click()
    page.get_by_label("Customer").select_option(label="BIGCO - Big Customer Inc")
    page.get_by_label("Ship from warehouse").select_option(label="MAIN - Main warehouse")
    page.get_by_label("Product for line 1").select_option(label="WIDGET-1 - Blue Widget")
    page.get_by_label("Quantity for line 1").fill("1000")
    page.get_by_role("button", name="Create order").click()
    page.get_by_role("button", name="Confirm order").click()
    expect(page.get_by_role("alert").filter(has_text="Insufficient available stock")).to_be_visible(); step("confirming more than the stock shows a clear error")
    shot("14-insufficient-stock")

    # ---- the payoff: dashboard and finance
    page.get_by_role("link", name="Dashboard", exact=True).click()
    expect(page.get_by_text("Balanced", exact=True)).to_be_visible()
    expect(page.get_by_text("500.00").first).to_be_visible(); step("dashboard: net income 500.00 and balance sheet balanced")
    shot("15-dashboard", full=True)
    page.get_by_role("link", name="Finance", exact=True).click()
    expect(page.get_by_text("Total assets")).to_be_visible(); shot("16-finance-statements", full=True)
    page.get_by_role("tab", name="Trial balance").click()
    expect(page.get_by_text("Debits equal credits")).to_be_visible(); shot("17-trial-balance"); step("trial balance: debits equal credits")
    page.get_by_role("tab", name="Journal").click()
    page.get_by_role("button", name=re.compile(r"JE-\d{4}-00001")).click()
    expect(page.get_by_role("dialog")).to_be_visible(); shot("18-journal-entry"); step("journal entry opens with its lines")
    page.keyboard.press("Escape")
    page.get_by_role("link", name="Inventory", exact=True).click()
    page.get_by_role("tab", name="Stock levels").click()
    expect(page.get_by_role("cell", name="WIDGET-1")).to_be_visible(); shot("19-stock-levels")
    page.get_by_role("tab", name="Movements").click(); shot("20-movements")

    # ---- sign out / session
    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(re.compile(r"/login")); step("sign out returns to login")
    page.get_by_label("Company").fill(SLUG); page.get_by_label("Email").fill(EMAIL); page.get_by_label("Password").fill("wrong-password-1")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_contain_text("Invalid credentials"); step("wrong password shows 'Invalid credentials'")
    shot("21-login-error")

    # ---- phone-sized screen
    m = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
    m.goto(BASE + "/login")
    m.get_by_label("Company").fill(SLUG); m.get_by_label("Email").fill(EMAIL); m.get_by_label("Password").fill(PASSWORD)
    m.get_by_role("button", name="Sign in").click()
    expect(m.get_by_role("heading", name="Dashboard")).to_be_visible()
    m.screenshot(path=f"{SHOTS}/22-mobile-dashboard.png", full_page=True)
    m.get_by_role("link", name="Sales", exact=True).click()
    expect(m.get_by_role("heading", name="Sales orders")).to_be_visible()
    m.screenshot(path=f"{SHOTS}/23-mobile-sales.png", full_page=True); step("phone-sized layout renders")
    overflow = m.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    assert not overflow, "the page scrolls sideways on a phone-sized screen"
    browser.close()

# The test deliberately provokes one 409 (not enough stock) and one 401 (wrong password); anything else is a bug.
unexpected = [x for x in problems if not re.search(r"status of (401|409)", x)]
print("\nbrowser problems:", unexpected or "none")
sys.exit(1 if unexpected else 0)
