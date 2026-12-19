import html
import smtplib
import ssl
import urllib.request
import urllib.error
import json
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Optional

from app import logger


def _quiet_mode() -> bool:
    try:
        from app.database import SessionLocal
        from app.services import monitoring
        db = SessionLocal()
        try:
            return monitoring.is_quiet(db)
        finally:
            db.close()
    except Exception:
        return False  # sans la base, mieux vaut notifier que se taire


class NotificationService:
    """
    Service d'envoi de notifications (SMTP par défaut, Apprise en option).
    Modes SMTP supportés : 'ssl' (port 465), 'starttls' (port 587), 'none' (plain).
    """

    def send(
        self,
        subject: str,
        body: str,
        config: dict,
        to_email: Optional[str] = None,
        kind: str = "info",
        severity: Optional[str] = None,
        link: Optional[str] = None,
        link_label: str = "",
    ) -> bool:
        """
        Envoie une notification selon la méthode configurée.
        kind : "alert" (avec sa sévérité), "manual" (envoyée par l'utilisateur lui-même) ou "info" (tout le reste :
        mots-clés, pilote automatique, résolutions, silences, méta-analyses planifiées).
        En mode discret, seules les alertes critiques et les envois manuels partent.
        link : adresse de l'alerte dans l'interface, ajoutée à la fin du message (jamais coupée par la limite de taille).
        """
        if kind != "manual" and not (kind == "alert" and (severity or "").lower() == "critical") and _quiet_mode():
            logger.info("Notification", f"Mode discret : non envoyée — {subject[:120]}")
            return False
        method = config.get("notification_method", "smtp")
        logger.debug("Notification", f"Méthode de notification : {method}")

        label = link_label or link
        footer = f"[{label}]({link})" if link else ""
        if method == "smtp":
            if link:
                body += f'<p><a href="{html.escape(link)}">{html.escape(label)}</a></p>'
            sent = self._send_smtp(subject, body, config, to_email)
        elif method == "apprise":
            sent = self._send_apprise(subject, body, config, footer)
        elif method == "discord":
            sent = self._send_discord(subject, body, config, footer, link)
        else:
            logger.warning("Notification", f"Méthode inconnue: {method}")
            return False
        from app.services import config_status
        config_status.record_send(method, sent)
        return sent

    def _send_smtp(
        self,
        subject: str,
        body: str,
        config: dict,
        to_email: Optional[str] = None,
    ) -> bool:
        """Envoie un email via SMTP (SSL, STARTTLS, ou plain)."""
        smtp_host = config.get("smtp_host", "")
        smtp_port = config.get("smtp_port", 587)
        smtp_user = config.get("smtp_user", "")
        smtp_password = config.get("smtp_password", "")
        smtp_recipient = config.get("smtp_recipient", "")

        # ssl_mode prioritaire ; fallback sur le champ legacy smtp_tls
        ssl_mode = config.get("smtp_ssl_mode", None)
        if not ssl_mode:
            ssl_mode = "starttls" if config.get("smtp_tls", True) else "none"

        recipient = to_email or smtp_recipient or smtp_user

        logger.debug("Notification", (
            f"SMTP → host={smtp_host} port={smtp_port} user={smtp_user} "
            f"mode={ssl_mode} recipient={recipient}"
        ))

        if not all([smtp_host, smtp_user, smtp_password]):
            logger.error("Notification", "Configuration SMTP incomplète (host/user/password manquants)")
            return False

        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = smtp_user
            msg["To"] = recipient
            msg.attach(MIMEText(body, "html"))

            context = ssl.create_default_context()

            if ssl_mode == "ssl":
                # Connexion directement en SSL (port 465)
                logger.debug("Notification", f"Connexion SMTP_SSL sur {smtp_host}:{smtp_port}")
                server = smtplib.SMTP_SSL(smtp_host, smtp_port, context=context)
                server.ehlo()
            else:
                # Connexion plain puis upgrade STARTTLS si demandé
                logger.debug("Notification", f"Connexion SMTP plain sur {smtp_host}:{smtp_port}")
                server = smtplib.SMTP(smtp_host, smtp_port)
                server.ehlo()
                if ssl_mode == "starttls":
                    logger.debug("Notification", "Lancement STARTTLS")
                    server.starttls(context=context)
                    server.ehlo()

            server.login(smtp_user, smtp_password)
            logger.debug("Notification", "Login SMTP réussi")
            server.sendmail(smtp_user, recipient, msg.as_string())
            server.quit()

            logger.info("Notification", f"Email envoyé à {recipient}")
            return True

        except Exception as e:
            logger.error("Notification", f"Erreur SMTP: {e}")
            return False

    def _send_apprise(
        self,
        subject: str,
        body: str,
        config: dict,
        footer: str = "",
    ) -> bool:
        """
        Envoie une notification via Apprise API.
        URL attendue : http://<host>:<port>/notify/<tag>
        ou            http://<host>:<port>/notify/?tag=<tag>
        """
        apprise_url = config.get("apprise_url", "")
        if not apprise_url:
            logger.warning("Notification", "URL Apprise non configurée")
            return False

        logger.debug("Notification", "Apprise POST")  # l'URL peut contenir des jetons

        try:
            # Discord et d'autres services ont des limites de caractères (souvent 2000).
            # On utilise la limite configurée (apprise_max_chars).
            max_chars = config.get("apprise_max_chars", 1900) - (len(footer) + 2 if footer else 0)
            safe_body = body
            if len(body) > max_chars:
                trunc_msg = "\n\n⚠️ **Message tronqué car trop long...**"
                safe_body = body[:max_chars - len(trunc_msg)] + trunc_msg
            if footer:
                safe_body += "\n\n" + footer

            payload = {
                "title": subject,
                "body": safe_body,
                "type": "info",
                "format": "markdown",  # On utilise maintenant le markdown pour Apprise (plus lisible sur Discord/Telegram)
            }
            
            apprise_tags = config.get("apprise_tags", "").strip()
            if apprise_tags:
                payload["tags"] = apprise_tags

            data_str = json.dumps(payload)
            logger.debug("Notification", f"Apprise Payload: {data_str}")
            
            data = data_str.encode("utf-8")
            req = urllib.request.Request(
                apprise_url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            with urllib.request.urlopen(req, timeout=10) as response:
                status = getattr(response, "status", 200)
                logger.debug("Notification", f"Apprise réponse HTTP {status}")
                return 200 <= status < 300

        except urllib.error.HTTPError as e:
            error_body = ""
            try:
                error_body = e.read().decode("utf-8")
            except:
                pass
            logger.error("Notification", f"Erreur Apprise HTTP {e.code}: {e.reason} - {error_body}")
            return False
        except Exception as e:
            logger.error("Notification", f"Erreur Apprise: {e}")
            return False

    def _send_discord(
        self,
        subject: str,
        body: str,
        config: dict,
        footer: str = "",
        link: Optional[str] = None,
    ) -> bool:
        """
        Envoie une notification via un Webhook Discord.
        """
        webhook_url = config.get("discord_webhook_url", "")
        if not webhook_url:
            logger.warning("Notification", "URL Webhook Discord non configurée")
            return False

        logger.debug("Notification", "Discord POST")  # l'URL du webhook est un secret

        try:
            # Discord limit is 2000 chars per embed description
            max_chars = 1900 - (len(footer) + 2 if footer else 0)
            safe_body = body
            if len(body) > max_chars:
                trunc_msg = "\n\n⚠️ **Message tronqué car trop long...**"
                safe_body = body[:max_chars - len(trunc_msg)] + trunc_msg
            if footer:
                safe_body += "\n\n" + footer

            color = 0x3498db
            if "CRITICAL" in subject or "🚨" in subject:
                color = 0xe74c3c
            elif "WARNING" in subject or "⚠️" in subject:
                color = 0xf1c40f
            elif "Test" in subject:
                color = 0x2ecc71

            payload = {
                "username": "LogWatchix",
                "embeds": [
                    {
                        "title": subject,
                        "description": safe_body,
                        "color": color,
                        **({"url": link} if link else {}),
                    }
                ]
            }

            data_str = json.dumps(payload)
            data = data_str.encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "LogWatchix/1.0"
                },
                method="POST",
            )

            with urllib.request.urlopen(req, timeout=10) as response:
                status = getattr(response, "status", 200)
                logger.debug("Notification", f"Discord réponse HTTP {status}")
                return 200 <= status < 300

        except urllib.error.HTTPError as e:
            error_body = ""
            try:
                error_body = e.read().decode("utf-8")
            except:
                pass
            logger.error("Notification", f"Erreur Discord HTTP {e.code}: {e.reason} - {error_body}")
            return False
        except Exception as e:
            logger.error("Notification", f"Erreur Discord: {e}")
            return False
