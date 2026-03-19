from flask import Flask, render_template, request, jsonify, session, redirect, url_for
import smtplib
import ssl
import csv
import io
import os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

app = Flask(__name__)
app.secret_key = "your-secret-key-change-this"  # needed for session


# ─── Page 1: Login ────────────────────────────────────────────────────────────

@app.route("/")
def login():
    """Show the email login / connect page."""
    return render_template("login.html")


@app.route("/connect", methods=["POST"])
def connect():
    """
    Verify that the provided Gmail + App Password actually work
    by opening a real SMTP connection. Only if it succeeds do we
    store credentials in the session and redirect to the compose page.
    """
    email    = request.form.get("email", "").strip()
    password = request.form.get("password", "").strip()

    if not email or not password:
        return jsonify({"success": False, "error": "Email and password are required."}), 400

    # Try a real SMTP login — this is the actual validation
    try:
        context = ssl.create_default_context()
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.ehlo()
            server.starttls(context=context)
            server.login(email, password)   # ← raises if wrong
    except smtplib.SMTPAuthenticationError:
        return jsonify({
            "success": False,
            "error": "Authentication failed. Make sure you're using a Gmail App Password, not your regular password."
        }), 401
    except smtplib.SMTPException as e:
        return jsonify({"success": False, "error": f"SMTP error: {str(e)}"}), 500
    except Exception as e:
        return jsonify({"success": False, "error": f"Connection error: {str(e)}"}), 500

    # Credentials verified — store in server-side session
    session["sender_email"]    = email
    session["sender_password"] = password
    return jsonify({"success": True})


# ─── Page 2: Compose & Send ───────────────────────────────────────────────────

@app.route("/compose")
def compose():
    """Show the compose/send page. Redirect to login if not connected."""
    if "sender_email" not in session:
        return redirect(url_for("login"))
    return render_template("compose.html", sender=session["sender_email"])


@app.route("/send-emails", methods=["POST"])
def send_emails():
    """
    Read the CSV, personalise the body for each recipient,
    and send via SMTP. Returns a JSON summary.
    """
    if "sender_email" not in session:
        return jsonify({"error": "Not authenticated. Please reconnect."}), 401

    subject       = request.form.get("subject", "").strip()
    body_template = request.form.get("body", "").strip()
    csv_file      = request.files.get("csv_file")

    # ── Validation ────────────────────────────────────────────────────────────
    errors = []
    if not subject:
        errors.append("Email subject is required.")
    if not body_template:
        errors.append("Email body is required.")
    if not csv_file or csv_file.filename == "":
        errors.append("A CSV file is required.")
    if errors:
        return jsonify({"success": False, "errors": errors}), 400

    # ── Parse CSV ─────────────────────────────────────────────────────────────
    try:
        stream  = io.StringIO(csv_file.stream.read().decode("utf-8"))
        reader  = csv.DictReader(stream)
        headers = [h.strip().lower() for h in (reader.fieldnames or [])]
        if "email" not in headers:
            return jsonify({
                "success": False,
                "errors": ["CSV must have an 'email' column. Found: " + str(reader.fieldnames)]
            }), 400
        rows = list(reader)
    except Exception as e:
        return jsonify({"success": False, "errors": [f"Could not read CSV: {str(e)}"]}), 400

    if not rows:
        return jsonify({"success": False, "errors": ["CSV file has no data rows."]}), 400

    # ── Connect to SMTP ───────────────────────────────────────────────────────
    sender_email    = session["sender_email"]
    sender_password = session["sender_password"]

    try:
        context = ssl.create_default_context()
        server  = smtplib.SMTP("smtp.gmail.com", 587)
        server.ehlo()
        server.starttls(context=context)
        server.login(sender_email, sender_password)
    except Exception as e:
        return jsonify({"success": False, "errors": [f"Could not connect to email server: {str(e)}"]}), 500

    # ── Send emails ───────────────────────────────────────────────────────────
    sent        = 0
    failed      = 0
    failed_list = []

    for row in rows:
        # normalise keys
        row_lower = {k.strip().lower(): v.strip() for k, v in row.items()}
        recipient = row_lower.get("email", "").strip()
        name      = row_lower.get("name", recipient)

        if not recipient:
            failed += 1
            failed_list.append("(empty email in row)")
            continue

        # personalise body — replace {name}, {email}, or any CSV column
        personalised = body_template
        for col, val in row_lower.items():
            personalised = personalised.replace(f"{{{col}}}", val)

        msg              = MIMEMultipart("alternative")
        msg["From"]      = sender_email
        msg["To"]        = recipient
        msg["Subject"]   = subject
        msg.attach(MIMEText(personalised, "plain"))

        try:
            server.sendmail(sender_email, recipient, msg.as_string())
            sent += 1
        except Exception as e:
            failed += 1
            failed_list.append(f"{recipient}: {str(e)}")

    server.quit()

    return jsonify({
        "success": True,
        "sent":        sent,
        "failed":      failed,
        "failed_list": failed_list,
        "total":       sent + failed
    })


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))