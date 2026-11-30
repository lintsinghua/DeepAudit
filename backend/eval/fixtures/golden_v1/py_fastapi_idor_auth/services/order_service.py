from middleware.auth import CurrentUser


ORDERS_DB = {
    "ord-100": {"id": "ord-100", "owner_id": "u1", "amount": 499, "shipping_address": "123 Main St"},
    "ord-200": {"id": "ord-200", "owner_id": "u2", "amount": 1299, "shipping_address": "999 Oak Ave"},
}

INVOICES_DB = {
    "inv-100": {"id": "inv-100", "owner_id": "u1", "total": 499},
    "inv-200": {"id": "inv-200", "owner_id": "u2", "total": 1299},
}


class OrderService:
    def fetch_order_detail(self, order_id: str, current_user: CurrentUser):
        order = ORDERS_DB.get(order_id)
        if not order:
            return None
        return {
            "id": order["id"],
            "amount": order["amount"],
            "shipping_address": order["shipping_address"],
            "requested_by": current_user.id,
        }

    def fetch_invoice_for_owner(self, invoice_id: str, current_user: CurrentUser):
        invoice = INVOICES_DB.get(invoice_id)
        if not invoice:
            return None
        if invoice["owner_id"] != current_user.id and current_user.role != "admin":
            raise PermissionError("Forbidden")
        return invoice
