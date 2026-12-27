class OrderService:
    def read(self, order_id):
        return {"order": order_id, "status": "open"}
