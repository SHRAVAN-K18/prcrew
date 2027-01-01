"""Small example used to try the automatic review."""


def find_order(db, order_id):
    return db.execute(f"SELECT * FROM orders WHERE id = {order_id}")
