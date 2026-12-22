from sqlalchemy import Column, Integer, String, Boolean, Float, DateTime, Text, ForeignKey
from sqlalchemy.orm import deferred, load_only, relationship
from sqlalchemy.sql import func
from datetime import datetime
import json as _json

from app.database import Base


class Rule(Base):
    __tablename__ = "rules"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    log_file_path = Column(String, nullable=False)
    keywords_json = Column(Text, default="[]")
    application_context = Column(Text, default="")
    enabled = Column(Boolean, default=True)
    notify_on_match = Column(Boolean, default=True)
    context_lines = Column(Integer, default=5)
    anti_spam_delay = Column(Integer, default=60)
    notify_severity_threshold = Column(String, default="info")
    last_position = Column(Float, default=0.0)
    last_learning_session_id = Column(Integer, nullable=True)  # dernière session d'auto-apprentissage
    excluded_patterns_json = Column(Text, default="[]")  # patterns d'exclusion (negative keywords)
    last_line_received_at = Column(DateTime, nullable=True)
    inactivity_warning_enabled = Column(Boolean, default=True)
    inactivity_period_hours = Column(Integer, default=1)
    inactivity_notify = Column(Boolean, default=True)
    inactivity_notified = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    # ── Resolution surveillance (MON-18) ──
    alert_status = Column(String, default="normal")          # 'normal' | 'alert' | 'resolving'
    alert_started_at = Column(DateTime, nullable=True)       # Timestamp du passage en alerte
    resolution_mode = Column(String, default="timeout")      # 'disabled' | 'timeout' | 'both' (timeout + lignes de succès) ; 'pattern' : ancien mode, migré en 'both'
    resolution_timeout_minutes = Column(Integer, default=30) # Durée sans erreur → résolu
    resolution_patterns_json = Column(Text, default="[]")    # Patterns de résolution (ex: ["connected", "restored"])
    resolution_ai_enabled = Column(Boolean, default=False)   # Validation IA optionnelle
    resolution_notify_search = Column(Boolean, default=False)# Notifier quand l'IA cherche
    resolution_notify_resolved = Column(Boolean, default=True)# Notifier quand résolu
    resolution_calm_mode = Column(String, default="adaptive") # 'adaptive' (3 × intervalle observé, min. timeout) | 'fixed'
    resolution_ai_mode = Column(String, default="ambiguous")  # 'ambiguous' (lignes de succès seulement) | 'always' | 'never'
    resolution_learn = Column(Boolean, default=True)          # Proposer des motifs appris par l'IA (validation utilisateur)
    probe_type = Column(String, default="none")               # Sonde de santé : 'none' | 'http' | 'tcp'
    probe_target = Column(String, default="")                 # URL (http) ou hôte:port (tcp)
    probe_expect = Column(String, default="")                 # Codes HTTP attendus (ex. "200" ou "200,204") ; vide = 2xx/3xx

    # ── Ajustement automatique des mots-clés (KW-2) ──
    diagnostic_link_ids_json = Column(Text, nullable=True)    # Connexions de diagnostic de la règle ; vide (NULL) = toutes
    keyword_tuning_mode = Column(String, default="auto")      # 'auto' (l'IA arbitre et applique) | 'suggest' | 'off'
    keyword_stats_json = Column(Text, default="{}")           # {"days": {date: {"lines": n, "hits": {motif: n}}}, "reviews": {motif: iso}}
    keyword_tuned_at = Column(DateTime, nullable=True)        # Dernière revue par l'arbitre

    # ── Pilote automatique (AP-1) ──
    autopilot_json = Column(Text, default="{}")               # état du pilote : voir app/services/autopilot.py
    signal_keywords_json = Column(Text, default="[]")         # mots-clés « signal ponctuel » : trace info close, pas une alerte

    def get_diagnostic_link_ids(self):
        """None : toutes les connexions. Une liste : seulement celles-là."""
        return _json.loads(self.diagnostic_link_ids_json) if self.diagnostic_link_ids_json else None

    def get_keywords(self):
        import json
        try:
            return json.loads(self.keywords_json) if self.keywords_json else []
        except json.JSONDecodeError:
            return []

    def set_keywords(self, keywords):
        import json
        self.keywords_json = json.dumps(keywords)

    def get_signal_keywords(self):
        """Mots-clés « signal ponctuel » encore présents dans la règle."""
        try:
            marked = {str(v).lower() for v in _json.loads(self.signal_keywords_json or "[]")}
        except ValueError:
            return []
        return [k for k in self.get_keywords() if k.lower() in marked]

    def set_signal(self, keyword: str, signal: bool):
        current = [k for k in self.get_signal_keywords() if k.lower() != keyword.lower()]
        self.signal_keywords_json = _json.dumps(current + ([keyword] if signal else []))

    def get_excluded_patterns(self):
        import json
        try:
            return json.loads(self.excluded_patterns_json) if self.excluded_patterns_json else []
        except json.JSONDecodeError:
            return []

    def set_excluded_patterns(self, patterns):
        import json
        self.excluded_patterns_json = json.dumps(patterns)

    def get_resolution_patterns(self):
        """Retourne une liste simple de strings pour la compatibilite avec le code existant."""
        try:
            data = _json.loads(self.resolution_patterns_json) if self.resolution_patterns_json else []
            if not data:
                return []
            # Format enrichi : [{"pattern": ..., "weight": ..., "error_keywords": [...]}]
            if isinstance(data[0], dict):
                return [item["pattern"] for item in data if item.get("pattern") and item.get("status", "active") == "active"]
            # Format legacy : ["pattern1", "pattern2"]
            return [str(p) for p in data if p]
        except Exception:
            return []

    def get_weighted_resolution_patterns(self):
        """Retourne la liste enrichie avec poids et mots-cles d'erreur associes."""
        try:
            data = _json.loads(self.resolution_patterns_json) if self.resolution_patterns_json else []
            if not data:
                return []
            if isinstance(data[0], dict):
                return data
            # Migration depuis le format legacy
            return [{"pattern": str(p), "weight": 1, "error_keywords": []} for p in data if p]
        except Exception:
            return []

    def set_resolution_patterns(self, patterns):
        """Accepte une liste de strings (format legacy) ou d'objets enrichis."""
        if patterns and isinstance(patterns[0], str):
            # Conversion depuis format legacy : preserve le poids existant si disponible
            existing = {item["pattern"]: item for item in self.get_weighted_resolution_patterns()}
            enriched = []
            for p in patterns:
                if p in existing:
                    enriched.append(existing[p])
                else:
                    enriched.append({"pattern": p, "weight": 1, "error_keywords": []})
            self.resolution_patterns_json = _json.dumps(enriched)
        else:
            self.resolution_patterns_json = _json.dumps(patterns)

    def set_weighted_resolution_patterns(self, weighted_patterns):
        """Enregistre directement la liste enrichie."""
        self.resolution_patterns_json = _json.dumps(weighted_patterns)

    def increment_pattern_weight(self, pattern: str, error_keywords: list = None):
        """Incremente le poids d'un pattern existant ou l'ajoute avec weight=1.
        Met a jour last_validated_at a la date courante."""
        weighted = self.get_weighted_resolution_patterns()
        now_iso = datetime.utcnow().isoformat() + "Z"
        found = False
        for item in weighted:
            if item.get("pattern", "").lower() == pattern.lower():
                item["weight"] = item.get("weight", 1) + 1
                item["last_validated_at"] = now_iso
                if error_keywords:
                    existing_kw = item.get("error_keywords", [])
                    for kw in error_keywords:
                        if kw.lower() not in [e.lower() for e in existing_kw]:
                            existing_kw.append(kw)
                    item["error_keywords"] = existing_kw
                found = True
                break
        if not found:
            weighted.append({
                "pattern": pattern,
                "weight": 1,
                "error_keywords": error_keywords or [],
                "last_validated_at": now_iso
            })
        self.set_weighted_resolution_patterns(weighted)

    def decrement_pattern_weight(self, pattern: str):
        """Decremente le poids d'un pattern (faux-positif utilisateur). Supprime si poids <= 0."""
        weighted = self.get_weighted_resolution_patterns()
        updated = []
        for item in weighted:
            if item.get("pattern", "").lower() == pattern.lower():
                new_weight = item.get("weight", 1) - 1
                if new_weight > 0:
                    item["weight"] = new_weight
                    updated.append(item)
                # Supprime si poids <= 0
            else:
                updated.append(item)
        self.set_weighted_resolution_patterns(updated)

    def get_active_weighted_patterns(self):
        """Motifs utilisés pour la détection (hors suggestions en attente et motifs refusés)."""
        return [p for p in self.get_weighted_resolution_patterns() if p.get("status", "active") == "active"]

    def suggest_pattern(self, pattern: str, error_keywords: list = None) -> bool:
        """Ajoute un motif appris en attente de validation. Faux s'il est déjà connu (actif, suggéré ou refusé)."""
        weighted = self.get_weighted_resolution_patterns()
        if any(item.get("pattern", "").lower() == pattern.lower() for item in weighted):
            return False
        weighted.append({
            "pattern": pattern,
            "weight": 1,
            "error_keywords": error_keywords or [],
            "status": "suggested",
            "origin": "learned",
            "last_validated_at": datetime.utcnow().isoformat() + "Z",  # une suggestion ignorée expire avec le decay
        })
        self.set_weighted_resolution_patterns(weighted)
        return True

    def set_pattern_status(self, pattern: str, status: str, origin: str = None) -> bool:
        """Change le statut d'un motif ('active' | 'rejected'), en l'ajoutant s'il n'existe pas."""
        weighted = self.get_weighted_resolution_patterns()
        now_iso = datetime.utcnow().isoformat() + "Z"
        for item in weighted:
            if item.get("pattern", "").lower() == pattern.lower():
                item["status"] = status
                item["last_validated_at"] = now_iso
                if origin:
                    item["origin"] = origin
                break
        else:
            weighted.append({"pattern": pattern, "weight": 1, "error_keywords": [], "status": status,
                             "origin": origin or "manual", "last_validated_at": now_iso})
        self.set_weighted_resolution_patterns(weighted)
        return True

    def remove_pattern(self, pattern: str):
        """Supprime un pattern specifique de la liste."""
        weighted = self.get_weighted_resolution_patterns()
        updated = [item for item in weighted if item.get("pattern", "").lower() != pattern.lower()]
        self.set_weighted_resolution_patterns(updated)


class Analysis(Base):
    __tablename__ = "analyses"

    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, index=True)
    detection_id = Column(String, index=True, nullable=True)  # UUID court de detection
    triggered_line = Column(Text, nullable=False)
    triggered_lines_json = Column(Text, nullable=True)  # {"total", "window_s", "lines": [brutes]} pour les envois groupés
    matched_keywords_json = Column(Text, default="[]")  # mots-cles ayant declenche la regle
    # Textes longs, lus une alerte à la fois : chargés seulement quand on y accède, jamais avec une liste
    context_before_json = deferred(Column(Text, default="[]"), group="detail")
    context_after_json = deferred(Column(Text, default="[]"), group="detail")
    ollama_response = Column(Text)
    summary = Column(Text, nullable=True)        # Résumé court (sortie structurée) — notifications, méta-analyse
    analysis_json = Column(Text, nullable=True)  # Réponse structurée brute du LLM
    prompt_json = deferred(Column(Text, nullable=True))    # Messages exacts envoyés au LLM (audit)
    answered_by = Column(String, nullable=True)  # « modèle · instance » quand un secours a répondu à la place du principal
    severity = Column(String, default="info")
    notified = Column(Boolean, default=False)
    viewed = Column(Boolean, default=False)
    analyzed_at = Column(DateTime, server_default=func.now())
    resolved_at = Column(DateTime, nullable=True)    # Quand la resolution a ete confirmee
    resolution_status = Column(String, nullable=True) # 'pending' | 'resolved' | 'false_positive'
    resolution_line = Column(Text, nullable=True)
    resolution_patterns_json = Column(Text, default="[]")
    resolution_ai_explanation = Column(Text, nullable=True)
    resolution_ai_confidence = Column(Integer, nullable=True)
    exclude_from_mttr = Column(Boolean, default=False)
    event_key = Column(String, nullable=True)  # Empreinte des signatures de ses lignes : même clé, même événement
    feedback = Column(String, nullable=True)  # 'irrelevant' : signalée « pas pertinente » par l'utilisateur
    triaged_at = Column(DateTime, nullable=True)  # Marquée comme lue par un tri de l'IA validé : permet d'annuler ce tri
    reused_from = Column(Integer, nullable=True)  # Répétition : verdict repris de cette analyse, sans appel à l'IA
    ai_failed_at = Column(DateTime, nullable=True)  # L'IA n'a pas répondu : en attente d'une nouvelle analyse
    ai_retries = Column(Integer, default=0)
    second_look_json = Column(Text, nullable=True)  # Second regard : contrôles faits par l'IA et gravité avant/après


def light_analysis(lines: bool = False):
    """Option de requête : de quoi compter des alertes sans charger leurs textes (lines : avec leurs lignes de log). Une
    page qui comptait 30 jours d'alertes chargeait plusieurs dizaines de Mo, que le processus gardait ensuite. Une colonne
    absente d'ici reste lisible, mais coûte une requête par alerte."""
    a = Analysis
    columns = [a.id, a.rule_id, a.detection_id, a.event_key, a.severity, a.notified, a.viewed, a.feedback, a.analyzed_at,
               a.resolved_at, a.resolution_status, a.resolution_line, a.exclude_from_mttr, a.matched_keywords_json]
    return load_only(*columns, *([a.triggered_line, a.triggered_lines_json] if lines else []))


class ResolutionVerdict(Base):
    """Trace chaque tentative de resolution (acceptee, rejetee, faux-positif).
    Permet l'audit complet des echanges IA internes lies au retour a la normale."""
    __tablename__ = "resolution_verdicts"

    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, index=True)
    trigger = Column(String)                          # Ex : "Pattern match: 'restored'" ou "Timeout (30 min)"
    ai_resolved = Column(Boolean, nullable=True)      # True/False/None (None = pas de validation IA)
    ai_confidence = Column(Integer, nullable=True)    # 0-100
    ai_explanation = Column(Text, nullable=True)      # Explication brute de l'IA
    outcome = Column(String)                          # 'accepted' | 'rejected_ai' | 'rejected_low_confidence' | 'accepted_no_ai' | 'manual' | 'false_positive_user'
    max_severity = Column(String, nullable=True)      # Severite max de l'alerte au moment du verdict
    context_lines_json = Column(Text, default="[]")   # Lignes de log envoyees a l'IA pour audit
    resolution_line = Column(Text, nullable=True)     # Ligne qui a declenche la tentative de resolution
    resolution_patterns_json = Column(Text, default="[]")  # Patterns ayant matche
    created_at = Column(DateTime, default=datetime.utcnow)





class GlobalConfig(Base):
    __tablename__ = "global_config"

    id = Column(Integer, primary_key=True, index=True)
    smtp_host = Column(String, default="")
    smtp_port = Column(Integer, default=587)
    smtp_user = Column(String, default="")
    smtp_password = Column(String, default="")
    smtp_recipient = Column(String, default="")
    smtp_tls = Column(Boolean, default=True)  # legacy
    smtp_ssl_mode = Column(String, default="starttls")  # 'ssl' | 'starttls' | 'none'
    event_keys_version = Column(Integer, default=0)  # Version du calcul des clés d'événement déjà appliquée aux analyses
    monitoring_paused = Column(Boolean, default=False)  # Interrupteur général : plus rien d'automatique tant qu'il est coupé
    monitoring_paused_at = Column(DateTime, nullable=True)
    quiet_mode = Column(Boolean, default=False)  # Mode discret : seules les alertes critiques sont notifiées
    quiet_mode_at = Column(DateTime, nullable=True)
    ai_outage_notified_at = Column(DateTime, nullable=True)  # Avis « l'IA ne répond pas » envoyé : un seul par panne
    ollama_url = Column(String, default="http://ollama:11434")
    ollama_model = Column(String, default="gemma4:e4b")
    ollama_temp = Column(Float, default=0.1)
    ollama_ctx = Column(Integer, default=32768)
    ollama_think = Column(Boolean, default=False)
    ollama_think_tools = Column(Boolean, default=True)  # chat, enquêtes, second regard : outils
    situation_ai = Column(Boolean, default=True)  # point de situation du dashboard rédigé par l'IA
    situation_text = Column(Text, nullable=True)
    situation_at = Column(DateTime, nullable=True)
    situation_key = Column(String, nullable=True)  # empreinte des faits au moment de la rédaction
    situation_lang = Column(String, nullable=True)
    system_prompt = Column(Text, default="")
    notification_method = Column(String, default="smtp")
    notification_state_json = Column(Text, default="{}")  # Derniers tests et envois, par méthode (voir config_status)
    apprise_url = Column(String, nullable=True)
    apprise_tags = Column(String, nullable=True)
    apprise_max_chars = Column(Integer, default=1900)
    max_log_chars = Column(Integer, default=5000)
    monitor_log_lines = Column(Integer, default=60)
    debug_mode = Column(Boolean, default=False)
    ollama_prompt_lang = Column(String, default='fr')  # 'fr' | 'en' — langue des prompts d'analyse
    site_lang = Column(String, default='fr')  # langue du site (header) — utilisée pour les notifications
    instance_name = Column(String, default='')  # nom de l'instance pour différencier les notifications multi-déploiement
    app_url = Column(String, default='')  # adresse de l'interface, pour le lien vers l'alerte dans les notifications ; vide : pas de lien
    chat_system_prompt = Column(Text, default="")
    chat_ollama_url = Column(String, default="")  # Serveur Ollama du Log chat ; vide : celui des analyses
    chat_ollama_model = Column(String, default="")  # Modèle du Log chat ; vide : celui des analyses
    ai_instances_json = Column(Text, default="[]")  # [{name, url}] : les serveurs Ollama nommés
    ollama_fallbacks_json = Column(Text, default="[]")  # [{url, model}] : secours des analyses, dans l'ordre
    chat_lang = Column(String, default="")  # Plus utilisée : le chat suit la langue du site
    cve_lookup_enabled = Column(Boolean, default=False)  # fiches CVE depuis NVD : une sortie vers Internet, au choix
    # Second regard pendant l'analyse automatique : contrôles en lecture seule sur les connexions de la règle
    second_look_enabled = Column(Boolean, default=False)
    second_look_include_info = Column(Boolean, default=False)  # par défaut : alertes warning et critical seulement
    second_look_may_lower = Column(Boolean, default=False)     # par défaut : il ne peut que relever la gravité
    chat_compression_mode = Column(String, default="")  # Contexte plein : "" (demander), summary, compact, truncate
    auto_delete_analyses = Column(Boolean, default=False)
    auto_delete_retention_days = Column(Integer, default=30)
    discord_webhook_url = Column(String, nullable=True)
    syslog_enabled = Column(Boolean, default=False)
    syslog_forward_addr = Column(String, nullable=True)  # Format 'IP:port' or 'IP' (default port 514)
    log_rotation_limit_mb = Column(Integer, default=10)
    # Diagnostic en lecture seule (outils du chat) : proxy du socket Docker et SSH limité à un script
    docker_proxy_url = Column(String, default="")   # ex. http://docker-proxy:2375
    ssh_host = Column(String, default="")
    ssh_port = Column(Integer, default=22)
    ssh_user = Column(String, default="")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

class ChatConversation(Base):
    __tablename__ = "chat_conversations"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    analysis_id = Column(Integer, ForeignKey("analyses.id"), nullable=True)
    
    # Compression fields
    compression_mode = Column(String, nullable=True) # 'compact', 'summary'
    compressed_context = Column(Text, nullable=True)
    compressed_at = Column(DateTime, nullable=True)
    auto_compression_mode = Column(String, nullable=True)  # Plus utilisée : le réglage est dans Configuration
    
    messages = relationship("ChatMessage", back_populates="conversation", cascade="all, delete-orphan")
    compressions = relationship("ChatCompression", back_populates="conversation", cascade="all, delete-orphan", order_by="ChatCompression.compressed_at")

class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id"))
    role = Column(String) # user, assistant
    content = Column(Text)
    metadata_json = Column(Text, nullable=True)  # {"tools": [trace des appels d'outils], "actions": [ids ChatAction]}
    created_at = Column(DateTime, default=datetime.utcnow)

    conversation = relationship("ChatConversation", back_populates="messages")


class ChatAction(Base):
    """Action proposée par le LLM dans le chat ; n'est exécutée qu'après confirmation explicite de l'utilisateur."""
    __tablename__ = "chat_actions"
    id              = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True)
    action          = Column(String)            # ex: 'add_excluded_pattern'
    params_json     = Column(Text, default="{}")
    reason          = Column(Text, nullable=True)
    status          = Column(String, default="pending")  # 'pending' | 'applied' | 'rejected' | 'failed'
    result          = Column(Text, nullable=True)
    created_at      = Column(DateTime, default=datetime.utcnow)
    decided_at      = Column(DateTime, nullable=True)


class ChatCompression(Base):
    """Historique de toutes les compressions d'une conversation (09-B)."""
    __tablename__ = "chat_compressions"
    id              = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id"))
    mode            = Column(String)   # 'compact' | 'summary' | 'truncate'
    content         = Column(Text)     # résumé compressé
    compressed_at   = Column(DateTime, default=datetime.utcnow)  # timestamp cutoff
    created_at      = Column(DateTime, default=datetime.utcnow)

    conversation = relationship("ChatConversation", back_populates="compressions")


class MetaAnalysisConfig(Base):
    __tablename__ = "meta_analysis_configs"
    id = Column(Integer, primary_key=True, index=True)
    rule_ids_json = Column(Text, default="[]")  # List of rule IDs to include. Empty means all rules.
    name = Column(String, nullable=False)
    schedule_type = Column(String, default="daily") # 'daily', 'weekly', 'monthly'
    schedule_time = Column(String, default="00:00") # 'HH:MM'
    schedule_day = Column(Integer, default=1)       # 1-7 for weekly, 1-31 for monthly
    enabled = Column(Boolean, default=True)
    notify_enabled = Column(Boolean, default=True)
    context_size = Column(Integer, default=16000)
    system_prompt = Column(Text, default="Tu es un expert DevOps. Analyse ces événements et fais une synthèse globale de la situation du service.")
    max_analyses = Column(Integer, default=50)
    last_run_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class MetaAnalysisResult(Base):
    __tablename__ = "meta_analysis_results"
    id = Column(Integer, primary_key=True, index=True)
    config_id = Column(Integer, ForeignKey("meta_analysis_configs.id", ondelete="CASCADE"))
    period_start = Column(DateTime)
    period_end = Column(DateTime)
    analyses_count = Column(Integer, default=0)
    detection_ids_json = Column(Text, default="[]")  # List of detection IDs included
    matched_keywords_json = Column(Text, default="[]")  # List of all keywords matched across all included analyses
    context_sent = Column(Text, nullable=True)  # Prompt exact envoyé au LLM
    ollama_response = Column(Text)
    tldr = Column(Text, nullable=True)         # Résumé court (sortie structurée) — notification, synthèse suivante
    status = Column(String, nullable=True)     # 'ok' | 'degraded' | 'critical'
    result_json = Column(Text, nullable=True)  # Réponse structurée brute du LLM
    created_at = Column(DateTime, default=datetime.utcnow)


class KeywordLearningSession(Base):
    __tablename__ = "keyword_learning_sessions"
    id                     = Column(Integer, primary_key=True, index=True)
    rule_id                = Column(Integer, nullable=True)          # null avant création de la règle
    log_file_path          = Column(String)
    period_start           = Column(DateTime)                        # UTC
    period_end             = Column(DateTime)                        # UTC
    granularity_s          = Column(Integer)                         # secondes par paquet
    max_chars_per_packet   = Column(Integer, default=5000)
    status                 = Column(String, default="pending")       # pending|scanning|refining|validated|reverted|error
    total_packets          = Column(Integer, default=0)
    completed_packets      = Column(Integer, default=0)
    raw_keywords_json      = Column(Text, default="[]")              # candidats bruts accumulés
    final_keywords_json    = Column(Text, default="[]")              # après raffinement
    raw_exclusions_json    = Column(Text, default="[]")              # exclusions brutes
    final_exclusions_json  = Column(Text, default="[]")              # exclusions retenues
    previous_keywords_json = Column(Text, default="[]")             # keywords avant learning (revert)
    previous_exclusions_json = Column(Text, default="[]")           # exclusions avant learning
    mode                   = Column(String, default="history")      # 'history' (période passée) | 'live' (observation)
    summary_json           = Column(Text, default="{}")             # {lines, templates, blind_spots, changes: [ids]}
    refine_rationale_json  = Column(Text, default="{}")             # {keyword: raison}
    ollama_log_json        = Column(Text, default="[]")              # [{packet_idx, window, chars, keywords}]
    error_message          = Column(Text, nullable=True)
    created_at             = Column(DateTime, default=datetime.utcnow)
    validated_at           = Column(DateTime, nullable=True)


class KeywordChange(Base):
    """Journal des ajustements de mots-clés et d'exclusions : appliqués par l'arbitre IA, proposés
    (mode suggestion ou garde-fou), refusés ou annulés. Un changement refusé ou annulé n'est plus reproposé."""
    __tablename__ = "keyword_changes"
    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, index=True)
    kind = Column(String)              # 'keyword' | 'exclusion'
    action = Column(String)            # 'add' | 'remove'
    value = Column(String)
    origin = Column(String)            # 'blind_spot' | 'noise' | 'feedback' | 'learning' | 'chat'
    status = Column(String, index=True)  # 'applied' | 'pending' | 'rejected' | 'reverted'
    reason = Column(Text, default="")
    confidence = Column(Integer, nullable=True)
    hold_reason = Column(String, nullable=True)  # Pourquoi l'arbitre n'a pas appliqué lui-même (mode suggestion, garde-fou…)
    evidence_json = Column(Text, default="{}")   # {examples: [...], count, per_day, severities}
    session_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    decided_at = Column(DateTime, nullable=True)


class CveEntry(Base):
    """Fiche d'un CVE tirée de NVD, gardée quelques jours : ces données changent peu et NVD limite les requêtes."""
    __tablename__ = "cve_entries"
    cve_id = Column(String, primary_key=True)
    data_json = Column(Text, nullable=False)
    fetched_at = Column(DateTime, default=datetime.utcnow)


class DiagnosticLink(Base):
    """Connexion de diagnostic en lecture seule : un proxy Docker ou un serveur en SSH limité."""
    __tablename__ = "diagnostic_links"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)  # l'IA la désigne par ce nom
    kind = Column(String, nullable=False)  # 'docker' | 'ssh' | 'web'
    docker_url = Column(String, default="")
    web_url = Column(String, default="")   # instance SearXNG
    ssh_host = Column(String, default="")
    ssh_port = Column(Integer, default=22)
    ssh_user = Column(String, default="")
    # La plateforme se déduit de l'utilisateur : root sur Unraid, le compte créé par le bloc sur Linux (jamais root)
    ssh_source = Column(String, default="")          # adresses mises dans from= du dernier bloc copié pour ce serveur
    ssh_script_version = Column(String, default="")  # version du script au dernier test réussi ; "0" : script sans numéro
    ssh_client_ip = Column(String, default="")       # adresse de LogWatchix vue par le serveur au dernier test réussi
    created_at = Column(DateTime, default=datetime.utcnow)


class SourceConnection(Base):
    """Connexion à une source que LogWatchix lit lui-même : Home Assistant (URL, jeton) ou serveur MQTT."""
    __tablename__ = "source_connections"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    kind = Column(String, nullable=False)  # 'homeassistant' | 'mqtt'
    address = Column(String, nullable=False)
    port = Column(Integer, nullable=True)
    username = Column(String, default="")
    secret = Column(String, default="")  # jeton ou mot de passe, jamais renvoyé par l'API
    use_tls = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class EventNote(Base):
    """Note de l'administrateur transmise à l'IA : sur un événement (event_key et signatures de ses lignes),
    ou sur toute la source de la règle (event_key vide). Survit aux analyses, suit la règle."""
    __tablename__ = "event_notes"
    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, index=True)
    event_key = Column(String, nullable=True)
    signatures_json = Column(Text, default="[]")
    text = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class KeywordTemplate(Base):
    """Modèle de ligne d'erreur qu'aucun mot-clé n'attrape (angle mort), compté au fil de l'eau."""
    __tablename__ = "keyword_templates"
    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, index=True)
    signature = Column(String)
    count = Column(Integer, default=0)
    first_seen = Column(DateTime)
    last_seen = Column(DateTime)
    examples_json = Column(Text, default="[]")
    status = Column(String, default="new")  # 'new' | 'ignored' | 'covered'
    reviewed_count = Column(Integer, default=0)  # Nombre d'occurrences lors de la dernière revue


class AuthState(Base):
    """Connexion à l'interface (facultative) : une seule ligne. Hors de global_config pour qu'une restauration de
    sauvegarde ne coupe ni ne remette jamais en place l'accès sans que ça se voie."""
    __tablename__ = "auth_state"
    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, default=False)
    password_hash = Column(String, nullable=True)  # scrypt, voir services/auth.py
    user_handle = Column(String, nullable=True)  # identifiant WebAuthn de l'utilisateur unique, base64url
    updated_at = Column(DateTime, default=datetime.utcnow)


class AuthPasskey(Base):
    """Clé d'accès (WebAuthn) liée au nom de domaine depuis lequel elle a été créée (rp_id)."""
    __tablename__ = "auth_passkeys"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, default="")
    credential_id = Column(String, unique=True, index=True)  # base64url
    public_key = Column(Text)  # base64url, clé publique COSE
    sign_count = Column(Integer, default=0)
    rp_id = Column(String)
    transports_json = Column(Text, default="[]")
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)


class AuthSession(Base):
    """Session ouverte dans un navigateur : seul le hachage du jeton du cookie est gardé."""
    __tablename__ = "auth_sessions"
    id = Column(Integer, primary_key=True, index=True)
    token_hash = Column(String, unique=True, index=True)
    method = Column(String, default="")  # 'passkey' | 'password' | 'setup'
    user_agent = Column(String, default="")
    ip = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    last_seen_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime)
