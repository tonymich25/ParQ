from datetime import datetime, time
from zoneinfo import ZoneInfo
from config import ParkingSpot, db

# The same choices the booking page offers.
OPENING_TIME = time(7, 0)
CLOSING_TIME = time(23, 45)
SLOT_MINUTES = 15


class InvalidBookingRequest(ValueError):
    """The message is shown to the customer."""


def validate_booking_request(data):
    """Return a trusted copy of a booking request sent by the browser."""
    try:
        spot_id = int(data.get('spotId'))
        booking_date = datetime.strptime(data.get('bookingDate'), '%Y-%m-%d').date()
        start_time = time(int(data.get('startHour')), int(data.get('startMinute')))
        end_time = time(int(data.get('endHour')), int(data.get('endMinute')))
    except (AttributeError, TypeError, ValueError):
        raise InvalidBookingRequest('Invalid booking details') from None

    if start_time.minute % SLOT_MINUTES or end_time.minute % SLOT_MINUTES:
        raise InvalidBookingRequest('Times must be in 15 minute steps')
    if end_time <= start_time:
        raise InvalidBookingRequest('End time must be after start time')
    if start_time < OPENING_TIME or end_time > CLOSING_TIME:
        raise InvalidBookingRequest('Bookings must be between 07:00 and 23:45')

    now = datetime.now(ZoneInfo("Europe/Nicosia")).replace(tzinfo=None)
    if datetime.combine(booking_date, end_time) <= now:
        raise InvalidBookingRequest('This time has already passed')

    spot = db.session.get(ParkingSpot, spot_id)
    if not spot:
        raise InvalidBookingRequest('Invalid spot')

    return {
        'spotId': spot.id,
        # Never the browser's value: a wrong lot would hide existing bookings for the spot.
        'parkingLotId': str(spot.parkingLotId),
        'bookingDate': booking_date.isoformat(),
        'startHour': f'{start_time.hour:02d}',
        'startMinute': f'{start_time.minute:02d}',
        'endHour': f'{end_time.hour:02d}',
        'endMinute': f'{end_time.minute:02d}',
    }
