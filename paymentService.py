import os, json, random, string, pymysql
from urllib import parse

DB_HOST = os.environ["DB_HOST"]
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
DB_NAME = os.environ["DB_NAME"]
DB_USER = os.environ["DB_USER"]
DB_PASS = os.environ["DB_PASS"]

def _resp(code, body):
    return {
        "statusCode": code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Allow-Methods": "POST,OPTIONS"
        },
        "body": json.dumps(body),
    }
    
def _token(n=24):
    alphabet = string.ascii_letters + string.digits
    return "PAY-" + "".join(random.choices(alphabet, k=n))

def _mysql():
    return pymysql.connect(
        host=DB_HOST, user=DB_USER, password=DB_PASS,
        database=DB_NAME, port=DB_PORT, autocommit=False,
        cursorclass=pymysql.cursors.DictCursor
    )

def lambda_handler(event, context):
    if event.get("httpMethod") != "POST":
        return _resp(405, {"error": "METHOD_NOT_ALLOWED"})

    try:
        payload = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _resp(400, {"error": "BAD_REQUEST", "message": "Body must be JSON"})

    holder_name = (payload.get("holder_name") or "").strip()
    card_num    = (payload.get("card_num") or "").replace(" ", "")
    exp_date    = (payload.get("exp_date") or "").strip()
    cvv         = (payload.get("cvv") or "").strip()  # ignored for storage
    amount_cents = payload.get("amount_cents")
    currency     = (payload.get("currency") or "USD").upper()

    # Basic required fields for the lab
    if not holder_name or not card_num or not exp_date:
        return _resp(400, {"error":"BAD_REQUEST", "message":"holder_name, card_num, exp_date required"})

    # Super light sanity checks (demo-level)
    if not card_num.isdigit() or len(card_num) < 12:
        return _resp(400, {"error":"BAD_CARD", "message":"card number looks invalid"})
    if len(exp_date) != 5 or exp_date[2] != "/":
        return _resp(400, {"error":"BAD_EXP", "message":"exp_date must be MM/YY"})

    last4 = card_num[-4:]
    token = _token()

    conn = None
    try:
        conn = _mysql()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO PAYMENT_TXN
                  (HOLDER_NAME, LAST4, EXP_DATE, AMOUNT_CENTS, CURRENCY, PAYMENT_TOKEN)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (holder_name, last4, exp_date, amount_cents, currency, token))
        conn.commit()
        # Return only the token + last4 for display
        return _resp(200, {
            "payment_token": token,
            "last4": last4,
            "currency": currency,
            "amount_cents": amount_cents
        })
    except Exception as e:
        if conn: conn.rollback()
        print("Payment DB error:", e)
        return _resp(502, {"error":"PAYMENT_DB_ERROR"})
    finally:
        if conn: conn.close()