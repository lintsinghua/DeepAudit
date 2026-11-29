from fastapi import FastAPI, Header, HTTPException
from middleware.auth import verify_bearer_token
from services.order_service import OrderService

app = FastAPI()
order_svc = OrderService()


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, authorization: str = Header(...)):
    user = verify_bearer_token(authorization)
    order = order_svc.fetch_order_detail(order_id, user)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@app.get("/api/invoices/{invoice_id}")
def get_invoice(invoice_id: str, authorization: str = Header(...)):
    user = verify_bearer_token(authorization)
    invoice = order_svc.fetch_invoice_for_owner(invoice_id, user)
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice
