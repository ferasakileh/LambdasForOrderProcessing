import os, json, random, string, decimal, pymysql
from urllib import request, parse, error

DB_HOST = os.environ.get("DB_HOST")
DB_USER = os.environ.get("DB_USER")
DB_PASS = os.environ.get("DB_PASS")
DB_NAME = os.environ.get("DB_NAME")
DB_PORT = int(os.environ.get("DB_PORT","3306"))
DEFAULT_WEIGHT = float(os.environ.get("DEFAULT_WEIGHT","1.0"))
BUSINESS_ID = os.environ.get("BUSINESS_ID")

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

def _resp(status, body):
    return {
        "statusCode": status,
        "headers":{"Content-Type":"application/json"},
        "body": json.dumps(body)
    }

def gen_token():
    return "SHIP-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=10))

def persist_shipping(conn, business_id, order_id, address, packets, weight_per_packet):
    token = gen_token()
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO SHIPPING_REQUESTS (token, business_id, order_id, address, packets, weight_per_packet)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (token, business_id, order_id, address, packets, float(weight_per_packet)))
    conn.commit()
    return token

def handle_api_post(event):
    try:
        body = json.loads(event.get("body") or "{}")
    except Exception:
        return _resp(400, {"error":"BAD_REQUEST","message":"body must be JSON"})
    business_id = body.get("businessId") or BUSINESS_ID
    address = body.get("address")
    packets = int(body.get("packets", 1))
    weight = float(body.get("weight", DEFAULT_WEIGHT))
    order_id = body.get("order_id")

    if not business_id or not address:
        return _resp(400, {"error":"BAD_REQUEST","message":"businessId and address required"})

    conn = get_db_connection()
    try:
        token = persist_shipping(conn, business_id, order_id, address, packets, weight)
    finally:
        conn.close()
    return _resp(200, {"token": token})

def handle_eventbridge_event(event):
    # EventBridge delivers top-level event with 'detail' field.
    # Expect detail to contain businessId, shippingAddress, items (list of line items)
    detail = event.get("detail", {})
    business_id = detail.get("businessId") or BUSINESS_ID
    shipping_address = detail.get("shippingAddress")
    order_id = detail.get("orderId")
    items = detail.get("items", [])

    if not business_id or not shipping_address or not items:
        return {"status":"error","message":"missing businessId/shippingAddress/items"}

    # each line item becomes one packet; weight = qty * DEFAULT_WEIGHT (or use item weight if present)
    conn = get_db_connection()
    tokens = []
    try:
        for line in items:
            # line expected: { "id": "...", "name": "...", "qty": N, "weight:" N }
            qty = int(line.get("qty", 1))
            packets = 1
            weight_per_packet = qty * float(line.get("weight", DEFAULT_WEIGHT))
            token = persist_shipping(conn, business_id, order_id, shipping_address, packets, weight_per_packet)
            tokens.append({"item_id": line.get("id"), "token": token})
    finally:
        conn.close()
    return {"status":"ok","tokens": tokens}

def lambda_handler(event, context):
    # Distinguish: API Gateway POST vs EventBridge event
    # EventBridge events have a 'source' and 'detail' fields. API Gateway will have 'httpMethod' or 'requestContext'.
    try:
        # API Gateway POST (proxy) has 'httpMethod' and 'body'
        if event.get("httpMethod"):
            return handle_api_post(event)

        # EventBridge has top-level 'source' and 'detail'
        if event.get("source") or event.get("detail"):
            res = handle_eventbridge_event(event)
            # EventBridge invocations are async; but returning status helps debugging
            return {"statusCode": 200, "body": json.dumps(res)}
        
        # fallback: try to treat as API
        return _resp(400, {"error":"BAD_REQUEST","message":"unknown event type"})
    except Exception as e:
        # log for CloudWatch
        print("Error:", str(e))
        return _resp(500, {"error":"SERVER_ERROR","message": str(e)})