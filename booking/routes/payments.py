import stripe
from flask import request, current_app, flash, redirect, url_for
from booking.booking.booking_service import confirm_booking
from booking.emit_utils.emit import emit_to_relevant_rooms_about_booking
from booking.pending_bookings.pending_bookings_db import delete_pending_booking
from booking.socket.socket_con_management import disconnect_user
from booking.utils import generate_qr_code
from booking.routes.views import booking_bp
from config import ParkingSpot, Booking, db

REQUIRED_METADATA = ('reservation_id', 'spot_id', 'parking_lot_id', 'booking_date', 'start_time', 'end_time', 'user_id')


@booking_bp.route('/payment_success', methods=['GET'])
def payment_success():
    return finish_payment(request.args.get('session_id'))


@booking_bp.route('/payment_success_direct', methods=['GET'])
def payment_success_direct():
    """Success URL for checkouts that were created while Redis was down"""
    return finish_payment(request.args.get('session_id'))


def finish_payment(session_id):
    """Create the booking for a paid session. Safe to call any number of times for one session."""
    if not session_id:
        current_app.logger.error("No session_id provided")
        flash("Invalid payment session. Please try again.", "error")
        return redirect(url_for('booking_bp.booking_form'))

    try:
        session = stripe.checkout.Session.retrieve(session_id)

        if session.payment_status != 'paid':
            flash("Payment not completed. Please try again.", "error")
            return redirect(url_for('booking_bp.booking_form'))

        metadata = {key: session.metadata.get(key) for key in REQUIRED_METADATA}
        if not all(metadata.values()):
            current_app.logger.error(f"Missing required metadata in Stripe session {session.id}")
            flash("Invalid payment session data. Please contact support.", "error")
            return redirect(url_for('booking_bp.booking_form'))

        spot = db.session.get(ParkingSpot, int(metadata['spot_id']))
        if not spot:
            current_app.logger.error(f"Spot not found: {metadata['spot_id']}")
            flash("Invalid spot. Please contact support.", "error")
            return redirect(url_for('booking_bp.booking_form'))

        # The checkout decides how it is confirmed, not the URL that was opened.
        direct = session.metadata.get('direct_booking') == 'true'
        result, status_code = confirm_booking(
            stripe_session_id=session.id,
            reservation_id=metadata['reservation_id'],
            spot_id=metadata['spot_id'],
            user_id=metadata['user_id'],
            booking_data=metadata,
            direct=direct
        )

        if direct:
            delete_pending_booking(metadata['reservation_id'])

        if status_code != 200:
            return refund_failed_booking(session)

        booking = db.session.get(Booking, result['booking_id'])
        if not booking:
            current_app.logger.warning(f"Booking not found in database: {result['booking_id']}")
            flash("Booking completed but details not found.", "warning")
            return redirect(url_for('dashboard.dashboard'))

        generate_qr_code(booking.id)

        if direct:
            emit_to_relevant_rooms_about_booking(spot, metadata['booking_date'], False, False)
        else:
            disconnect_user(session)

        flash("Your booking and payment were successful!", "success")
        return redirect(url_for('dashboard.dashboard'))

    except stripe.error.StripeError as e:
        current_app.logger.error(f"Stripe error while finishing payment: {str(e)}", exc_info=True)
        flash("Payment processing error. Please contact support.", "error")
        return redirect(url_for('booking_bp.booking_form'))
    except Exception as e:
        # The booking may already be saved, so never refund from here.
        db.session.rollback()
        current_app.logger.error(f"Unexpected error while finishing payment: {str(e)}", exc_info=True)
        flash("Payment received! If your booking doesn't appear, contact support.", "warning")
        return redirect(url_for('dashboard.dashboard'))


def refund_failed_booking(session):
    """Refund a session that has no booking. Repeated calls refund only once."""
    try:
        refund = stripe.Refund.create(
            payment_intent=session.payment_intent,
            idempotency_key=f"refund_{session.id}"
        )
        current_app.logger.info(f"Refund issued: {refund.id}")
        flash("Booking failed. Refund issued. Please try again.", "error")
    except stripe.error.StripeError as e:
        if e.code == 'charge_already_refunded':
            flash("Booking failed. Your payment has already been refunded.", "error")
        else:
            current_app.logger.error(f"Refund failed: {str(e)}")
            flash("Booking failed. Please contact support for refund.", "error")
    return redirect(url_for('booking_bp.booking_form'))
