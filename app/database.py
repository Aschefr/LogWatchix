from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
import os
SQLALCHEMY_DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./data/sentinel.db")

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def init_db():
    """Crée les tables si elles n'existent pas."""
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)

    # Migrations manuelles (sûres : ignorées si la colonne existe déjà)
    from sqlalchemy import text
    migrations = [
        "ALTER TABLE global_config ADD COLUMN smtp_recipient VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN smtp_ssl_mode VARCHAR DEFAULT 'starttls'",
        "ALTER TABLE global_config ADD COLUMN debug_mode BOOLEAN DEFAULT 0",
        "ALTER TABLE rules ADD COLUMN context_lines INTEGER DEFAULT 5",
        "ALTER TABLE rules ADD COLUMN anti_spam_delay INTEGER DEFAULT 60",
        "ALTER TABLE rules ADD COLUMN notify_severity_threshold VARCHAR DEFAULT 'info'",
        "ALTER TABLE global_config ADD COLUMN apprise_tags VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN apprise_max_chars INTEGER DEFAULT 1900",
        "ALTER TABLE global_config ADD COLUMN max_log_chars INTEGER DEFAULT 5000",
        "ALTER TABLE analyses ADD COLUMN detection_id VARCHAR DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN matched_keywords_json TEXT DEFAULT '[]'",
        "ALTER TABLE global_config ADD COLUMN monitor_log_lines INTEGER DEFAULT 60",
        "ALTER TABLE global_config ADD COLUMN ollama_temp FLOAT DEFAULT 0.1",
        "ALTER TABLE global_config ADD COLUMN ollama_ctx INTEGER DEFAULT 4096",
        "ALTER TABLE global_config ADD COLUMN ollama_think BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN ollama_think_tools BOOLEAN DEFAULT 1",
        "ALTER TABLE global_config ADD COLUMN situation_ai BOOLEAN DEFAULT 1",
        "ALTER TABLE global_config ADD COLUMN situation_text TEXT",
        "ALTER TABLE global_config ADD COLUMN situation_at DATETIME",
        "ALTER TABLE global_config ADD COLUMN situation_key VARCHAR",
        "ALTER TABLE global_config ADD COLUMN situation_lang VARCHAR",
        "ALTER TABLE meta_analysis_configs ADD COLUMN schedule_type VARCHAR DEFAULT 'daily'",
        "ALTER TABLE meta_analysis_configs ADD COLUMN schedule_time VARCHAR DEFAULT '00:00'",
        "ALTER TABLE meta_analysis_configs ADD COLUMN schedule_day INTEGER DEFAULT 1",
        "ALTER TABLE meta_analysis_results ADD COLUMN context_sent TEXT DEFAULT NULL",
        "ALTER TABLE rules ADD COLUMN last_learning_session_id INTEGER DEFAULT NULL",
        "ALTER TABLE global_config ADD COLUMN ollama_prompt_lang VARCHAR DEFAULT 'fr'",
        "ALTER TABLE rules ADD COLUMN excluded_patterns_json TEXT DEFAULT '[]'",
        "ALTER TABLE global_config ADD COLUMN auto_delete_analyses BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN auto_delete_retention_days INTEGER DEFAULT 30",
        "ALTER TABLE global_config ADD COLUMN chat_system_prompt TEXT DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN chat_lang VARCHAR DEFAULT ''",
        "ALTER TABLE rules ADD COLUMN last_line_received_at DATETIME DEFAULT NULL",
        "ALTER TABLE rules ADD COLUMN inactivity_warning_enabled BOOLEAN DEFAULT 1",
        "ALTER TABLE rules ADD COLUMN inactivity_period_hours INTEGER DEFAULT 1",
        "ALTER TABLE rules ADD COLUMN inactivity_notify BOOLEAN DEFAULT 1",
        "ALTER TABLE rules ADD COLUMN inactivity_notified BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN site_lang VARCHAR DEFAULT 'fr'",
        "ALTER TABLE chat_conversations ADD COLUMN compression_mode VARCHAR DEFAULT NULL",
        "ALTER TABLE chat_conversations ADD COLUMN compressed_context TEXT DEFAULT NULL",
        "ALTER TABLE chat_conversations ADD COLUMN compressed_at DATETIME DEFAULT NULL",
        "ALTER TABLE global_config ADD COLUMN instance_name VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN discord_webhook_url VARCHAR DEFAULT NULL",
        "ALTER TABLE keyword_learning_sessions ADD COLUMN raw_exclusions_json TEXT DEFAULT '[]'",
        "ALTER TABLE keyword_learning_sessions ADD COLUMN final_exclusions_json TEXT DEFAULT '[]'",
        # CHAT-09
        "ALTER TABLE chat_conversations ADD COLUMN auto_compression_mode VARCHAR DEFAULT NULL",
        """CREATE TABLE IF NOT EXISTS chat_compressions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER REFERENCES chat_conversations(id),
            mode TEXT,
            content TEXT,
            compressed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )""",
        "ALTER TABLE analyses ADD COLUMN viewed BOOLEAN DEFAULT 0",
        # MON-18: Resolution surveillance
        "ALTER TABLE rules ADD COLUMN alert_status VARCHAR DEFAULT 'normal'",
        "ALTER TABLE rules ADD COLUMN alert_started_at DATETIME DEFAULT NULL",
        "ALTER TABLE rules ADD COLUMN resolution_mode VARCHAR DEFAULT 'timeout'",
        "ALTER TABLE rules ADD COLUMN resolution_timeout_minutes INTEGER DEFAULT 30",
        "ALTER TABLE rules ADD COLUMN resolution_patterns_json TEXT DEFAULT '[]'",
        "ALTER TABLE rules ADD COLUMN resolution_ai_enabled BOOLEAN DEFAULT 0",
        "ALTER TABLE rules ADD COLUMN resolution_notify_search BOOLEAN DEFAULT 0",
        "ALTER TABLE rules ADD COLUMN resolution_notify_resolved BOOLEAN DEFAULT 1",
        "ALTER TABLE analyses ADD COLUMN resolved_at DATETIME DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN resolution_status VARCHAR DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN resolution_line TEXT DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN resolution_patterns_json TEXT DEFAULT '[]'",
        "ALTER TABLE analyses ADD COLUMN resolution_ai_explanation TEXT DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN resolution_ai_confidence INTEGER DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN exclude_from_mttr BOOLEAN DEFAULT 0",
        "UPDATE analyses SET resolved_at = datetime(analyzed_at, '+5 minutes'), exclude_from_mttr = 1 WHERE resolution_status = 'resolved' AND resolved_at IS NULL",
        # MON-19 / MON-20: Resolution verdict tracing + severity filtering
        """CREATE TABLE IF NOT EXISTS resolution_verdicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            trigger TEXT,
            ai_resolved BOOLEAN,
            ai_confidence INTEGER,
            ai_explanation TEXT,
            outcome TEXT NOT NULL,
            max_severity TEXT,
            context_lines_json TEXT DEFAULT '[]',
            resolution_line TEXT,
            resolution_patterns_json TEXT DEFAULT '[]',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )""",
        "ALTER TABLE global_config ADD COLUMN syslog_enabled BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN syslog_forward_addr VARCHAR DEFAULT NULL",
        "ALTER TABLE global_config ADD COLUMN log_rotation_limit_mb INTEGER DEFAULT 10",
        # LLM-P0: lignes brutes ayant déclenché l'analyse (rejouables par le retry)
        "ALTER TABLE analyses ADD COLUMN triggered_lines_json TEXT DEFAULT NULL",
        # LLM-P2: sortie structurée + prompt envoyé
        "ALTER TABLE analyses ADD COLUMN summary TEXT DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN analysis_json TEXT DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN prompt_json TEXT DEFAULT NULL",
        # LLM-P3: trace des outils du chat (la table chat_actions est créée par create_all)
        "ALTER TABLE chat_messages ADD COLUMN metadata_json TEXT DEFAULT NULL",
        # LLM-P5: méta-analyse structurée
        "ALTER TABLE meta_analysis_results ADD COLUMN tldr TEXT DEFAULT NULL",
        "ALTER TABLE meta_analysis_results ADD COLUMN status VARCHAR DEFAULT NULL",
        "ALTER TABLE meta_analysis_results ADD COLUMN result_json TEXT DEFAULT NULL",
        # RES-14: calme adaptatif, sonde de santé, modes de validation IA, motifs suggérés
        "ALTER TABLE rules ADD COLUMN resolution_calm_mode VARCHAR DEFAULT 'adaptive'",
        "ALTER TABLE rules ADD COLUMN resolution_ai_mode VARCHAR DEFAULT NULL",
        "UPDATE rules SET resolution_ai_mode = CASE WHEN resolution_ai_enabled THEN 'ambiguous' ELSE 'never' END WHERE resolution_ai_mode IS NULL",
        "UPDATE rules SET resolution_mode = 'both' WHERE resolution_mode = 'pattern'",
        "ALTER TABLE rules ADD COLUMN resolution_learn BOOLEAN DEFAULT 1",
        "ALTER TABLE rules ADD COLUMN probe_type VARCHAR DEFAULT 'none'",
        "ALTER TABLE rules ADD COLUMN probe_target VARCHAR DEFAULT ''",
        "ALTER TABLE rules ADD COLUMN probe_expect VARCHAR DEFAULT ''",
        # DIAG-01: diagnostic Docker (proxy en lecture seule) et serveur (SSH limité)
        "ALTER TABLE global_config ADD COLUMN docker_proxy_url VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN ssh_host VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN ssh_port INTEGER DEFAULT 22",
        "ALTER TABLE global_config ADD COLUMN ssh_user VARCHAR DEFAULT ''",
        "ALTER TABLE rules ADD COLUMN diagnostic_link_ids_json TEXT",
        # KW-2: ajustement automatique des mots-clés (tables keyword_changes / keyword_templates créées par create_all)
        "ALTER TABLE rules ADD COLUMN keyword_tuning_mode VARCHAR DEFAULT 'auto'",
        "ALTER TABLE rules ADD COLUMN keyword_stats_json TEXT DEFAULT '{}'",
        "ALTER TABLE rules ADD COLUMN keyword_tuned_at DATETIME DEFAULT NULL",
        "ALTER TABLE analyses ADD COLUMN feedback VARCHAR DEFAULT NULL",
        "ALTER TABLE keyword_learning_sessions ADD COLUMN previous_exclusions_json TEXT DEFAULT '[]'",
        "ALTER TABLE keyword_learning_sessions ADD COLUMN mode VARCHAR DEFAULT 'history'",
        "ALTER TABLE keyword_learning_sessions ADD COLUMN summary_json TEXT DEFAULT '{}'",
        # AP-1: pilote automatique
        "ALTER TABLE rules ADD COLUMN autopilot_json TEXT DEFAULT '{}'",
        # Page Configuration : derniers tests et envois de notification
        "ALTER TABLE global_config ADD COLUMN notification_state_json TEXT DEFAULT '{}'",
        "ALTER TABLE global_config ADD COLUMN event_keys_version INTEGER DEFAULT 0",
        "ALTER TABLE analyses ADD COLUMN reused_from INTEGER",
        # Interrupteur général de la surveillance
        "ALTER TABLE global_config ADD COLUMN monitoring_paused BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN monitoring_paused_at DATETIME",
        # Mode discret : seules les alertes critiques sont notifiées
        "ALTER TABLE global_config ADD COLUMN quiet_mode BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN quiet_mode_at DATETIME",
        # Regroupement des analyses par événement
        "ALTER TABLE analyses ADD COLUMN event_key VARCHAR",
        "CREATE INDEX IF NOT EXISTS ix_analyses_rule_event ON analyses (rule_id, event_key)",
        # Tri des non lues par l'IA
        "ALTER TABLE analyses ADD COLUMN triaged_at DATETIME",
        # Analyses ratées faute d'IA : reprises à son retour
        "ALTER TABLE analyses ADD COLUMN ai_failed_at DATETIME",
        "ALTER TABLE analyses ADD COLUMN ai_retries INTEGER DEFAULT 0",
        "CREATE INDEX IF NOT EXISTS ix_analyses_ai_failed ON analyses (ai_failed_at)",
        "ALTER TABLE global_config ADD COLUMN ai_outage_notified_at DATETIME",
        # Second regard pendant l'analyse automatique
        "ALTER TABLE analyses ADD COLUMN second_look_json TEXT",
        "ALTER TABLE global_config ADD COLUMN second_look_enabled BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN second_look_include_info BOOLEAN DEFAULT 0",
        "ALTER TABLE global_config ADD COLUMN second_look_may_lower BOOLEAN DEFAULT 0",
    ]

    migrations += [
        # Sous ce minimum, les plus grosses alertes seraient coupées
        "UPDATE global_config SET ollama_ctx = 8192 WHERE ollama_ctx < 8192",
        # La langue des analyses suit désormais celle du site
        "UPDATE global_config SET ollama_prompt_lang = site_lang WHERE site_lang IS NOT NULL AND site_lang != ''",
        "ALTER TABLE global_config ADD COLUMN chat_compression_mode VARCHAR DEFAULT ''",
        # Le mode « compacter » est remplacé par le résumé ancré (2026-11-08)
        "UPDATE global_config SET chat_compression_mode = 'summary' WHERE chat_compression_mode = 'compact'",
        # Recherche web et fiches CVE
        "ALTER TABLE diagnostic_links ADD COLUMN web_url VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN cve_lookup_enabled BOOLEAN DEFAULT 0",
        # Bloc d'installation par serveur et script à mettre à jour, retenus sur la connexion SSH
        "ALTER TABLE diagnostic_links ADD COLUMN ssh_source VARCHAR DEFAULT ''",
        "ALTER TABLE diagnostic_links ADD COLUMN ssh_script_version VARCHAR DEFAULT ''",
        "ALTER TABLE diagnostic_links ADD COLUMN ssh_client_ip VARCHAR DEFAULT ''",
        # Le chat suit la langue du site : l'ancien prompt par défaut imposerait une langue
        """UPDATE global_config SET chat_system_prompt = '' WHERE chat_system_prompt IN (
            'Tu es un expert DevOps francophone. Réponds en français de manière directe et concise.',
            'You are an English-speaking DevOps expert. Answer in English directly and concisely.')""",
        # Les titres ne portent plus d'emoji : la page dessine ses propres repères
        "UPDATE chat_conversations SET title = substr(title, 3) WHERE title LIKE '🔎 %'",
        # Mots-clés « signal ponctuel »
        "ALTER TABLE rules ADD COLUMN signal_keywords_json TEXT DEFAULT '[]'",
        # Serveur et modèle propres au Log chat (vide : comme les analyses)
        "ALTER TABLE global_config ADD COLUMN chat_ollama_url VARCHAR DEFAULT ''",
        "ALTER TABLE global_config ADD COLUMN chat_ollama_model VARCHAR DEFAULT ''",
        # Instances IA nommées et secours des analyses
        "ALTER TABLE global_config ADD COLUMN ai_instances_json TEXT DEFAULT '[]'",
        "ALTER TABLE global_config ADD COLUMN ollama_fallbacks_json TEXT DEFAULT '[]'",
        "ALTER TABLE analyses ADD COLUMN answered_by VARCHAR",
        # Adresse de l'interface, pour le lien vers l'alerte dans les notifications
        "ALTER TABLE global_config ADD COLUMN app_url VARCHAR DEFAULT ''",
    ]

    with engine.connect() as conn:
        for sql in migrations:
            try:
                conn.execute(text(sql))
                conn.commit()
            except Exception:
                pass  # Colonne déjà présente

    from app.services import diagnostics
    from app.services import analysis_events  # enregistre aussi le calcul de la clé à la création d'une analyse
    db = SessionLocal()
    try:
        analysis_events.backfill(db)
        analysis_events.rekey(db)
        diagnostics.migrate_legacy(db)
    finally:
        db.close()
