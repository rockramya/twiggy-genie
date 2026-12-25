
import asyncio

from database import SessionLocal
from models import Order

ORDER_STATES = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED"
]


async def order_status_simulator():
    while True:
        db = SessionLocal()

        try:
            orders = db.query(Order).filter(
                Order.status.in_(ORDER_STATES[:-1])
            ).all()

            for order in orders:
                current_index = ORDER_STATES.index(
                    order.status
                )

                next_status = ORDER_STATES[
                    current_index + 1
                ]

                order.status = next_status

            db.commit()

        except Exception as exc:
            db.rollback()
            print("Simulator error:", exc)

        finally:
            db.close()

        await asyncio.sleep(20)
