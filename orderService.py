import os, json, random, string, pymysql
from urllib import request, parse, error

# === Environment Variables ===
INVENTORY_BASE_URL = os.environ.get("INVENTORY_BASE_URL")  # e.g., .../dev/inventory-management/inventory
PAYMENT_API_URL = os.environ.get("PAYMENT_API_URL", "https://7bnptjgmw6.execute-api.us-east-2.amazonaws.com/dev/payment")

DB_HOST = os.environ.get("DB_HOST")
DB_USER = os.environ.get("DB_USER")
DB_PASS = os.environ.get("DB_PASS")
DB_NAME = os.environ.get("DB_NAME")
DB_PORT = int(os.environ.get("DB_PORT", "3306"))


# === Utility Functions ===
def _resp(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body),
    }

def get_db_connection():
    return pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASS,
        database=DB_NAME,
        port=DB_PORT,
        autocommit=False,
        cursorclass=pymysql.cursors.DictCursor,
    )

def _fetch_item(item_id):
    if not INVENTORY_BASE_URL:
        raise RuntimeError("INVENTORY_BASE_URL env var is not set")
    url = f"{INVENTORY_BASE_URL}/items/{parse.quote(str(item_id))}"
    req = request.Request(url, method="GET", headers={"User-Agent": "order-lambda"})
    with request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))

def _row_exists(cur, table, id_value):
    cur.execute(f"SELECT 1 FROM {table} WHERE ID = %s LIMIT 1", (id_value,))
    return cur.fetchone() is not None


# === New Helper: Call Payment API ===
def _call_payment(payment_obj, amount_cents):
    """Posts payment info to the Payment microservice and returns its JSON result."""
    payload = {
        "holder_name": payment_obj.get("holder_name"),
        "card_num": payment_obj.get("card_num"),
        "exp_date": payment_obj.get("exp_date"),
        "cvv": payment_obj.get("cvv"),
        "amount_cents": amount_cents
    }

    req = request.Request(
        PAYMENT_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


# === Lambda Entry Point ===
def lambda_handler(event, context):
    # ---- Parse Input ----
    try:
        payload = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _resp(400, {"error": "BAD_REQUEST", "message": "Body must be JSON"})

    items = payload.get("items") or []
    customer_name = payload.get("customer_name")
    customer_email = payload.get("customer_email")
    shipping_info_id = payload.get("shipping_info_id")
    payment_info_id = payload.get("payment_info_id")
    shipping_obj = payload.get("shipping") or {}
    payment_obj = payload.get("payment") or {}

    if not items:
        return _resp(400, {"error": "BAD_REQUEST", "message": "Missing items[]"})
    if not customer_name:
        return _resp(400, {"error": "BAD_REQUEST", "message": "Missing customer_name"})
    if not customer_email:
        return _resp(400, {"error": "BAD_REQUEST", "message": "Missing customer_email"})

    # ---- Inventory Validation ----
    shortages = []
    try:
        for line in items:
            item_id = line.get("id")
            qty = int(line.get("qty", 0))
            if not item_id or qty <= 0:
                return _resp(400, {"error": "BAD_REQUEST", "message": "Each item needs id and qty>0"})
            inv = _fetch_item(item_id)
            available = (inv or {}).get("availableQty", 0)
            if available < qty:
                shortages.append({"id": item_id, "available": available, "requested": qty})
    except RuntimeError as e:
        return _resp(500, {"error": "CONFIG_ERROR", "message": str(e)})
    except error.HTTPError as e:
        return _resp(502, {"error": "INVENTORY_HTTP", "status": e.code})
    except error.URLError as e:
        return _resp(502, {"error": "INVENTORY_NETWORK", "message": str(e.reason)})

    if shortages:
        return _resp(400, {"error": "INSUFFICIENT_QTY", "details": shortages})

    # ---- Payment Processing ----
    try:
        total_amount_cents = sum(int(line["qty"]) * 100 for line in items)  # placeholder $1 per item
        pay_result = _call_payment(payment_obj, total_amount_cents)
        payment_token = pay_result.get("payment_token")
        last4 = pay_result.get("last4")

        if not payment_token:
            return _resp(502, {"error": "PAYMENT_FAILED", "message": "No payment token returned"})

    except error.HTTPError as e:
        msg = e.read().decode("utf-8") if hasattr(e, "read") else str(e)
        return _resp(502, {"error": "PAYMENT_HTTP", "status": e.code, "message": msg})
    except error.URLError as e:
        return _resp(502, {"error": "PAYMENT_NETWORK", "message": str(e.reason)})
    except Exception as e:
        print("Payment service error:", e)
        return _resp(502, {"error": "PAYMENT_SERVICE_ERROR", "message": str(e)})

    # ---- Generate Confirmation Code ----
    conf = "ORD-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))

    # ---- Database Work ----
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            # 1) Ensure SHIPPING_INFO
            if shipping_info_id:
                if not _row_exists(cur, "SHIPPING_INFO", shipping_info_id):
                    if not shipping_obj:
                        return _resp(400, {"error": "BAD_REQUEST", "message": "shipping_info_id not found and no shipping object provided"})
                    cur.execute("""
                        INSERT INTO SHIPPING_INFO (ADDRESS1, ADDRESS2, CITY, STATE, COUNTRY, POSTAL_CODE, EMAIL)
                        VALUES (%s,%s,%s,%s,%s,%s,%s)
                    """, (
                        shipping_obj.get("address1"), shipping_obj.get("address2"),
                        shipping_obj.get("city"), shipping_obj.get("state"),
                        shipping_obj.get("country"), shipping_obj.get("postal_code"),
                        shipping_obj.get("email"),
                    ))
                    shipping_info_id = cur.lastrowid
            else:
                cur.execute("""
                    INSERT INTO SHIPPING_INFO (ADDRESS1, ADDRESS2, CITY, STATE, COUNTRY, POSTAL_CODE, EMAIL)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                """, (
                    shipping_obj.get("address1"), shipping_obj.get("address2"),
                    shipping_obj.get("city"), shipping_obj.get("state"),
                    shipping_obj.get("country"), shipping_obj.get("postal_code"),
                    shipping_obj.get("email"),
                ))
                shipping_info_id = cur.lastrowid

            # 2) Ensure PAYMENT_INFO (local placeholder)
            if payment_info_id:
                if not _row_exists(cur, "PAYMENT_INFO", payment_info_id):
                    if not payment_obj:
                        return _resp(400, {"error": "BAD_REQUEST", "message": "payment_info_id not found and no payment object provided"})
                    cur.execute("""
                        INSERT INTO PAYMENT_INFO (HOLDER_NAME, CARD_NUM, EXP_DATE, CVV)
                        VALUES (%s,%s,%s,%s)
                    """, (
                        payment_obj.get("holder_name"),
                        payment_obj.get("card_num"),
                        payment_obj.get("exp_date"),
                        payment_obj.get("cvv"),
                    ))
                    payment_info_id = cur.lastrowid
            else:
                cur.execute("""
                    INSERT INTO PAYMENT_INFO (HOLDER_NAME, CARD_NUM, EXP_DATE, CVV)
                    VALUES (%s,%s,%s,%s)
                """, (
                    payment_obj.get("holder_name"),
                    payment_obj.get("card_num"),
                    payment_obj.get("exp_date"),
                    payment_obj.get("cvv"),
                ))
                payment_info_id = cur.lastrowid

            # 3) Insert Order with Payment Token
            cur.execute("""
                INSERT INTO CUSTOMER_ORDER
                    (CUSTOMER_NAME, CUSTOMER_EMAIL, STATUS, SHIPPING_INFO_ID_FK, PAYMENT_INFO_ID_FK, PAYMENT_TOKEN, LAST4)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
            """, (
                customer_name, customer_email, "New",
                shipping_info_id, payment_info_id, payment_token, last4
            ))
            order_id = cur.lastrowid

            # 4) Insert Line Items
            for line in items:
                cur.execute("""
                    INSERT INTO CUSTOMER_ORDER_LINE_ITEM
                      (ITEM_NUMBER, ITEM_NAME, QUANTITY, CUSTOMER_ORDER_ID_FK)
                    VALUES (%s,%s,%s,%s)
                """, (
                    line.get("id"), line.get("name", ""), int(line.get("qty", 1)), order_id
                ))

        conn.commit()
        return _resp(200, {"confirmation": conf, "order_id": order_id, "payment_token": payment_token, "last4": last4})

    except Exception as e:
        if conn:
            conn.rollback()
        print("DB error:", e)
        return _resp(500, {"error": "DB_ERROR", "message": str(e)})
    finally:
        if conn:
            conn.close()
