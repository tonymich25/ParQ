import uuid
import redis
from sqlalchemy import select
from flask import current_app
from datetime import datetime
from config import redis_client, db, ParkingSpot, Booking, PendingBooking, socketio
from booking.redis.redis_utils import redis_delete_lease, redis_acquire_lease
from booking.booking.idempotency import check_idempotency, store_idempotency_result
from zoneinfo import ZoneInfo
from booking.utils import calculate_price
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type


@retry(
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=4),
    retry=retry_if_exception_type(redis.RedisError),
    reraise=True
)
def acquire_lease_safe(spot_id, user_id, parking_lot_id, booking_date, start_time, end_time, ttl=240,
                       reservation_id=None):
    """Try to acquire a lease with retries."""

    redis_available = socketio.server.manager.redis_available

    if not redis_available:
        raise redis.RedisError("Redis circuit open - using fallback mode")

    try:
        success = acquire_lease(
            spot_id=spot_id,
            user_id=user_id,
            parking_lot_id=parking_lot_id,
            booking_date=booking_date,
            start_time=start_time,
            end_time=end_time,
            ttl=ttl,
            reservation_id=reservation_id
        )
        return success
    except redis.RedisError as e:
        current_app.logger.warning(f"Redis error: {e}")
        raise e


def acquire_lease(spot_id, user_id, parking_lot_id, booking_date, start_time, end_time, ttl=240, reservation_id=None):

    def ensure_24h_format(time_str):
        try:
            if ':' in time_str:
                parts = time_str.split(':')
                hour = int(parts[0])
                minute = int(parts[1]) if len(parts) > 1 else 0
                return f"{hour:02d}:{minute:02d}"
        except (ValueError, TypeError):
            pass
        return time_str

    start_time_24h = ensure_24h_format(start_time)
    end_time_24h = ensure_24h_format(end_time)

    lease_key = f"spot_lease:{spot_id}_{booking_date}"

    # Idempotency check first
    if reservation_id is not None:
        existing_lease = redis_client.get(lease_key)

        if isinstance(existing_lease, bytes):
            existing_lease = existing_lease.decode('utf-8')

        if existing_lease and existing_lease == reservation_id:
            print(f"Idempotent success - reservation {reservation_id} already exists")
            return reservation_id

    # Generate new ID if needed
    if reservation_id is None:
        reservation_id = str(uuid.uuid4())

    print(f"Attempting to acquire lease for spot {spot_id}")
    print(f"Key: {lease_key}")
    print(f"Reservation ID: {reservation_id}")
    print(f"User: {user_id}, Lot: {parking_lot_id}")
    print(f"Date: {booking_date}, Time: {start_time}-{end_time}")

    lease_data = {
        'user_id': str(user_id),
        'spot_id': str(spot_id),
        'parking_lot_id': str(parking_lot_id),
        'booking_date': booking_date,
        'start_time': start_time_24h,
        'end_time': end_time_24h,
        'created_at': datetime.now(ZoneInfo("Europe/Nicosia")).isoformat()
    }

    # Store metadata with TTL
    try:
        redis_client.hset(f"lease_data:{reservation_id}", mapping=lease_data)
        redis_client.expire(f"lease_data:{reservation_id}", ttl + 60)
    except Exception as e:
        print(f"Failed to store lease metadata: {str(e)}")
        return None

    # Now acquire the lease
    result = redis_acquire_lease(redis_client, lease_key, reservation_id, ttl)
    print(f"Redis acquire result: {result}")

    if not result:
        print(f"FAILED - Could not acquire lease for spot {spot_id}")
        # Clean up metadata if lease acquisition failed
        redis_client.delete(f"lease_data:{reservation_id}")
        return None

    print(f"SUCCESS - Lease acquired for spot {spot_id}")
    return reservation_id


def confirm_booking(stripe_session_id, reservation_id, spot_id, user_id, booking_data, direct=False):
    """Turn a paid Stripe session into a booking, at most once.

    Returns (result, 200) if the booking exists, including when an earlier call created it.
    Any other status means this session has no booking and never will, so it can be refunded.
    """
    try:
        # Read Redis before locking. A Redis call can switch to another greenlet, and if that one
        # waits for the same database lock, the whole eventlet worker hangs.
        lease_problem = None if direct else _find_lease_problem(reservation_id, spot_id, user_id, booking_data)

        # Every call for this spot waits here, so a repeated call sees the first one's outcome.
        spot = _lock_spot(spot_id)

        outcome = _find_outcome(stripe_session_id)
        if outcome:
            db.session.rollback()
            return outcome

        problem = lease_problem
        if direct:
            problem = _find_pending_conflict(reservation_id, spot, booking_data)
        if not problem and _has_booking_conflict(spot, booking_data):
            problem = "Spot no longer available"

        if problem:
            result = {"status": "error", "message": problem}
            store_idempotency_result(_idempotency_key(stripe_session_id), result)
            db.session.commit()
            current_app.logger.error(f"Booking for reservation {reservation_id} refused: {problem}")
            return result, 409

        booking = create_booking_from_data(spot, user_id, booking_data, stripe_session_id)
        db.session.add(booking)
        db.session.flush()
        result = {"status": "success", "booking_id": booking.id}
        store_idempotency_result(_idempotency_key(stripe_session_id), result)
        db.session.commit()

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Booking confirmation failed: {str(e)}", exc_info=True)
        return _record_failure(stripe_session_id, spot_id)

    current_app.logger.info(f"Booking confirmed: {result['booking_id']}")

    if not direct:
        # The booking is saved, so a cleanup error must not be reported as a failure.
        try:
            lease_key = f"spot_lease:{spot_id}_{booking_data['booking_date']}"
            redis_delete_lease(redis_client, lease_key, reservation_id)
            redis_client.delete(f"lease_data:{reservation_id}")
        except redis.RedisError as e:
            current_app.logger.warning(f"Lease cleanup failed: {str(e)}")

    return result, 200


def _idempotency_key(stripe_session_id):
    return f"stripe_{stripe_session_id}"


def _lock_spot(spot_id):
    return db.session.execute(
        select(ParkingSpot)
        .where(ParkingSpot.id == int(spot_id))
        .with_for_update()
    ).scalar_one()


def _find_outcome(stripe_session_id):
    """Return the saved outcome for this session, or None if it has not been processed."""
    booking = Booking.query.filter_by(stripe_session_id=stripe_session_id).first()
    if booking:
        return {"status": "success", "booking_id": booking.id}, 200

    result, found = check_idempotency(_idempotency_key(stripe_session_id))
    if found:
        return result, 200 if result.get("status") == "success" else 409
    return None


def _record_failure(stripe_session_id, spot_id):
    """Save the failure before a refund, so the same session cannot create a booking later.

    If this raises, nothing was saved and the caller must not refund.
    """
    _lock_spot(spot_id)
    outcome = _find_outcome(stripe_session_id)
    if outcome:
        db.session.rollback()
        return outcome

    result = {"status": "error", "message": "Internal server error"}
    store_idempotency_result(_idempotency_key(stripe_session_id), result)
    db.session.commit()
    return result, 500


def _find_lease_problem(reservation_id, spot_id, user_id, booking_data):
    lease = redis_client.get(f"spot_lease:{spot_id}_{booking_data['booking_date']}")
    if lease is None:
        return "Lease expired or not found"
    if _to_text(lease) != reservation_id:
        return "Lease validation failed - spot taken by another user"

    lease_data = {_to_text(k): _to_text(v) for k, v in redis_client.hgetall(f"lease_data:{reservation_id}").items()}
    if not lease_data:
        return "Lease metadata not found"
    if lease_data.get('user_id') != str(user_id) or lease_data.get('spot_id') != str(spot_id):
        return "Lease metadata validation failed"
    return None


def _to_text(value):
    return value.decode('utf-8') if isinstance(value, bytes) else value


def _find_pending_conflict(reservation_id, spot, booking_data):
    start_time, end_time = _parse_times(booking_data)
    conflict = PendingBooking.query.filter(
        PendingBooking.spot_id == spot.id,
        PendingBooking.parking_lot_id == int(booking_data['parking_lot_id']),
        PendingBooking.booking_date == booking_data['booking_date'],
        PendingBooking.start_time < end_time,
        PendingBooking.end_time > start_time,
        PendingBooking.reservation_id != reservation_id
    ).first()
    return "Spot reserved by someone else" if conflict else None


def _has_booking_conflict(spot, booking_data):
    start_time, end_time = _parse_times(booking_data)
    return Booking.query.filter(
        Booking.spot_id == spot.id,
        Booking.parking_lot_id == int(booking_data['parking_lot_id']),
        Booking.bookingDate == booking_data['booking_date'],
        Booking.startTime < end_time,
        Booking.endTime > start_time
    ).count() > 0


def _parse_times(booking_data):
    return (datetime.strptime(booking_data['start_time'], '%H:%M').time(),
            datetime.strptime(booking_data['end_time'], '%H:%M').time())


def create_booking_from_data(spot, user_id, booking_data, stripe_session_id):
    start_time, end_time = _parse_times(booking_data)

    return Booking(
        userid=int(user_id),
        parking_lot_id=int(booking_data['parking_lot_id']),
        spot_id=spot.id,
        bookingDate=datetime.strptime(booking_data['booking_date'], '%Y-%m-%d').date(),
        startTime=start_time,
        endTime=end_time,
        amount=calculate_price(
            start_time,
            end_time,
            spot.pricePerHour
        ),
        stripe_session_id=stripe_session_id
    )
