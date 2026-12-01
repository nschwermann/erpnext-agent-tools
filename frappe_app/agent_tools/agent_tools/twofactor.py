"""Enroll a user in authenticator-app 2FA without email.

Frappe's "OTP App" method emails each user a QR code at their first login, so it needs outgoing
email. `enroll` instead creates the user's secret on the server (stored encrypted, where Frappe
keeps it), marks the setup done, and returns the `otpauth://` URI to the caller. Put that URI in
the user's password manager as a one-time-password field (1Password does this), or show it as a
QR code to an authenticator app. Administrator only, over HTTPS.

Turning 2FA on is separate: System Settings > Enable Two Factor Auth, method "OTP App", and
"Two Factor Authentication" on the roles it applies to. API key logins don't use 2FA.
"""

import frappe
from frappe import _


@frappe.whitelist(methods=["POST"])
def enroll(user: str, reset: int = 0) -> dict:
	if frappe.session.user != "Administrator":
		frappe.throw(_("Only Administrator can enroll a user in 2FA"), frappe.PermissionError)
	if not frappe.db.exists("User", user):
		frappe.throw(_("No user {0}").format(user))

	import pyotp
	from frappe.twofactor import clear_default, get_default, set_default
	from frappe.utils.password import encrypt

	if get_default(user + "_otpsecret"):
		if not int(reset):
			frappe.throw(_("{0} is already enrolled; pass reset=1 to issue a new secret").format(user))
		clear_default(user + "_otpsecret")
		clear_default(user + "_otplogin")

	# 160 bits, where Frappe's own would be 80: current authenticator libraries want at least 112.
	secret = pyotp.random_base32(32)
	set_default(user + "_otpsecret", encrypt(secret))  # where and how Frappe keeps it
	set_default(user + "_otplogin", 1)  # the setup Frappe would otherwise email is done
	frappe.db.commit()
	issuer = frappe.db.get_single_value("System Settings", "otp_issuer_name") or "ERPNext"
	return {"otpauth": pyotp.TOTP(secret).provisioning_uri(name=user, issuer_name=issuer)}
