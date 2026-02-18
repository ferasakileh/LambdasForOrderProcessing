import os
import json
import pymysql

DB_HOST = os.environ["DB_HOST"]
DB_USER = os.environ["DB_USER"]
DB_PASS = os.environ["DB_PASS"]
DB_NAME = os.environ["DB_NAME"]
DB_PORT = int(os.environ.get("DB_PORT", "3306"))

def _resp(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*"
        },
        "body": json.dumps(body)
    }

def _row_to_item(row):
    # ITEM table columns in this order:
    # ITEM_ID, NAME, AVAILABLE_QUANTITY, UNIT_PRICE, IMAGE, DESCRIPTION
    item_id, name, available, price, image, desc_ = row
    return {
        "id": item_id,
        "name": name,
        "availableQty": int(available),
        "price": float(price),
        "image": image,
        "description": desc_,
    }

def _conn():
    return pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASS,
        database=DB_NAME,
        port=DB_PORT,
        autocommit=True,
        cursorclass=pymysql.cursors.Cursor,
    )

def lambda_handler(event, context):
    method = (event or {}).get("httpMethod")
    path   = (event or {}).get("path", "")
    qsp    = (event or {}).get("queryStringParameters") or {}
    pp     = (event or {}).get("pathParameters") or {}

    if method != "GET":
        return _resp(405, {"error": "METHOD_NOT_ALLOWED"})

    conn = None
    cur = None
    try:
        conn = _conn()
        cur = conn.cursor()

        # GET /inventory-management/inventory
        if path.endswith("/inventory-management/inventory"):
            cur.execute("""
                SELECT ITEM_ID, NAME, AVAILABLE_QUANTITY, UNIT_PRICE, IMAGE, DESCRIPTION
                FROM ITEM
                ORDER BY NAME
            """)
            rows = cur.fetchall()
            return _resp(200, [_row_to_item(r) for r in rows])

        # GET /inventory-management/inventory/items?name=foo
        if path.endswith("/inventory-management/inventory/items") and "name" in qsp:
            cur.execute("""
                SELECT ITEM_ID, NAME, AVAILABLE_QUANTITY, UNIT_PRICE, IMAGE, DESCRIPTION
                FROM ITEM
                WHERE NAME LIKE %s
                ORDER BY NAME
            """, (f"%{qsp['name']}%",))
            rows = cur.fetchall()
            return _resp(200, [_row_to_item(r) for r in rows])

        # GET /inventory-management/inventory/items/{id}
        if "/inventory-management/inventory/items/" in path and pp.get("id"):
            cur.execute("""
                SELECT ITEM_ID, NAME, AVAILABLE_QUANTITY, UNIT_PRICE, IMAGE, DESCRIPTION
                FROM ITEM
                WHERE ITEM_ID = %s
            """, (pp["id"],))
            row = cur.fetchone()
            if not row:
                return _resp(404, {"error": "NOT_FOUND", "id": pp["id"]})
            return _resp(200, _row_to_item(row))

        return _resp(404, {"error": "ROUTE_NOT_FOUND", "path": path})

    except Exception as e:
        print("Inventory Lambda error:", repr(e))
        return _resp(500, {"error": "SERVER_ERROR"})
    finally:
        try:
            if cur: cur.close()
        except Exception:
            pass
        try:
            if conn: conn.close()
        except Exception:
            pass
