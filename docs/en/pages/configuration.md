# Global Configuration

![Global Configuration](../../../screenshots/log-to-llm-sentinel_config.png)

The **Configuration** page is the single place for the AI model, notifications, sources, diagnostics, data and backups.

## Tabs and their state
The seven tabs at the top of the page each show the real state of what they configure, in text and with a colored dot.

| Tab | What it can say |
|---|---|
| **Ollama** | Connected with its model, model missing, unreachable, or not set up |
| **Notifications** | Incomplete, not tested, or the result and time of the latest test or real send. Changing the settings of the method brings it back to *not tested*: an older success no longer proves anything. |
| **Sources** | Syslog off, not listening, on with nothing received in 7 days, or the number of sources and the latest line |
| **Diagnostics** | Which Docker and server connections are set up. This is checked by **Test and save** in that tab, not every time the page opens. |
| **Data** | Size of the data folder and how long data is kept |
| **Advanced** | Whether debug mode is on |
| **Access** | Sign-in off, or on with its passkeys and password |

If the state cannot be read, the page says it is unknown.

Under the tabs, a bar lists the sections of the open tab. It stays under the header while you scroll, highlights the section you are reading, and a click takes you to another one. In **Diagnostics**, the [second look](../features/second-look.md) comes first.

## Saving
A setting is saved when you leave its field (or press Enter), and the result shows next to the field. A failure stays visible until the next attempt. **Test** buttons use what you just typed. A saved SMTP password is never sent back to the page: leave the field empty to keep it.

---

## 1. Ollama tab
* **AI instances**: the Ollama servers LogWatchix can use, each with a name and its address (default: `http://host.docker.internal:11434` for Docker hosts). Each line shows whether the server answers and how many models it has. The instance used by the analyses cannot be removed until another one takes its place; removing the chat's instance puts the chat back on the analysis setting.
* **Analysis model**: the instance, then the model, used by the analyses. The model list comes from that instance.
* **Backups**: optional instance-and-model pairs, tried in order when the analysis model is unreachable or answers with an error (server down, model missing, out of memory). Never because it is slow, and never once an answer has started. The alert then says which backup answered. Everything the AI judges without the chat can use them: alerts, investigations, resolution checks, the situation summary, meta-analyses. The Log chat has none: it must know which model it talks to.
* **Model (Manual Override)**: Text field to specify a model manually (e.g., `llama3:latest`).
* **Test Ollama**: checks the server and the chosen model. When the server answers but the model is not installed, it says the connection is fine and offers to download that model, or to pick one of the recommended models. Only a server that does not answer shows as an error.
* **Which model to choose**: the [recommended models](../features/recommended-models.md) (*Minimum* for an 8 GB card, *Recommended* for 12 GB, *Top quality*), with their memory and speed as measured. One click selects a model if it is installed, otherwise prepares its download.
* **Download a model**: enter any model tag and click **Download** to pull it onto the host.
* **Context**: 8K to 128K, 32K recommended. 8K is enough for alerts; with the chat, keep at least 16K, as its tools alone take 1,500 to 2,300 tokens. Meta-analyses and the chat use the same value, which also avoids reloading the model. If another app uses the same model on the same Ollama server, give it the same size: Ollama reloads a model whenever the size asked for changes (16 to 42 s for `qwen3.8:27b`). How many log lines the AI receives for an alert follows from it, so there is no separate limit to set.
* **Situation summary written by the AI**: on by default. The short paragraph at the top of the [Dashboard](dashboard.md), rewritten only when the situation changes. Off, the dashboard keeps the facts without the paragraph.
* **Thinking for analyses**: off by default. For models that can think before answering. It applies to everything the AI judges without tools: alerts, the unread triage, resolution checks, the keyword arbiter, the situation summary and meta-analyses. On alerts it brought no gain and made each analysis three times slower; on the triage, `gemma4:e4b` made the same choices for 32 events out of 36 and took three times longer.
* **Chat model**: optional, any model of any AI instance, for example a bigger one for your questions while the analyses keep a small, fast one. On another instance, the chat has its own queue and never waits for, or slows down, the analyses. It can also be changed from the model tile of the [Log Chat](chat.md) page.
* **Chat instructions**: optional text added to every [Log Chat](chat.md) conversation, such as your setup or the tone you want.
* **When the context is full**: what the chat does when a conversation exceeds what the model can read at once: ask, summarize with the AI, or forget the oldest messages.
* **Thinking for the chat and investigations**: on by default, also used by the [second look](../features/second-look.md). Without it, the smallest recommended model often asked for an ID instead of looking it up with its tools.

The folded *How these models were chosen* panel under the recommended models shows each model's score out of 10 with the four measured tasks and their weights, the recommended model for each graphics card size, the rules that give the labels, and the measurements behind these settings.

The temperature is set to 0.2, and analyses and the chat are written in the site's language: the study behind these recommendations settled both, so there is nothing to adjust.

---

## 2. Notifications tab
![Notifications tab](../../../screenshots/log-to-llm-sentinel_config_notifications.png)

* **Instance Name**: Prefixed in notification subjects, to tell several LogWatchix instances apart.
* **Primary Notification Method**: Dropdown selector to choose between `Email (SMTP)`, `Apprise`, or `Discord Webhook`.
* **SMTP Settings**:
  * *SMTP Host / Port*: Address of your email provider (e.g., `smtp.gmail.com`).
  * *Encryption Mode*: Choose `TLS / STARTTLS` (Port 587), `SSL / TLS` (Port 465), or none.
  * *Credentials*: Username and Password fields.
  * *Recipient*: Address where alert emails are sent.
  * *Test SMTP Button*: Sends a test email to verify credentials.
* **Apprise Settings**:
  * *Apprise URL*: The target URL of your Apprise agent endpoint.
  * *Apprise Tags*: Comma-separated tags to route alerts.
  * *Character Limit (AI Summary)*: Sets the character threshold before compressing text for mobile-friendly alerts.
  * *Test Apprise Button*: Sends a test notification.
* **Discord Settings**:
  * *Discord Webhook URL*: Paste your Discord channel integration webhook.
  * *Character Limit (AI Summary)*: The same limit as for Apprise, with presets for Discord, Telegram and SMS.
  * *Test Discord Button*: Sends a test message.

---

## 3. Sources tab
![Sources tab](../../../screenshots/log-to-llm-sentinel_config_sources.png)

**Detected sources** lists the hosts that sent lines in the last 7 days and the rule following each one, with a link to create the rule when there is none.

LogWatchix listens on UDP port 514 inside the container (mapped to host port 10514 by default):
* **Enable Syslog Receiver**: Master checkbox to activate the UDP listener.
* **Forwarding Address (Relay)**: Enter an IP:Port to forward raw incoming Syslog packets to another destination (e.g., a secondary NAS or SIEM server).
* **Copy Helpers**: Displays the host's LAN IP address and ports to quickly configure remote syslog clients (e.g., Unraid, routers, switches).

### Sending UniFi logs to LogWatchix
UniFi has **two separate syslog settings**, and the first one alone does not send network events (seen on a UDM SE with UniFi Network 10.6):

| Setting | Where | What it sends |
|---|---|---|
| **Activity Logging (Syslog)** | Settings > CyberSecure > Traffic Logging | UniFi Network events (WiFi clients, threats, internet failover) and device logs |
| **System Logging / SIEM** | Integrations (Control Plane) | UniFi OS events only (admin logins, configuration changes). Its *Send Test Event* works even when no network event is sent. |

To receive network events, in **Activity Logging (Syslog)** choose **SIEM Server**, enter LogWatchix's address and syslog port (10514 by default), then select the contents:
* **Keep**: Clients, Security Detections, Critical, Triggers, and the others you need. Access Points and Switches send few lines.
* **Leave out at first**: **Firewall Default Policy** and **Gateway**. With them, one network sent about 800 lines per minute, mostly firewall lines and DNS queries, which also reveal what your devices visit.
* **Leave unchecked**: Debug Logs and Netconsole. UniFi warns that debug logs greatly increase the volume and may contain sensitive information.

The console uses **two host names**: `Dream Machine Special Edition` for UniFi OS events and `Dream-Machine-Special-Edition` for network events (from the console's name). Create the rule on the name with hyphens: the rule form lists the detected hosts.

---

## 4. Data tab
![Data tab](../../../screenshots/log-to-llm-sentinel_config_data.png)

**Maintenance** also holds two resets, each with a confirmation: **Reset the MTTR** removes already resolved incidents from the calculation and keeps the analyses; **Delete all analyses** permanently deletes every analysis of every rule.

* **Auto-Delete Old Data**: Toggle switch to purge old logs.
* **Retention Period**: Purge frequency (`1 week`, `1 month`, `6 months`, `1 year`).
* **Maximum log file size**: Size at which Syslog and Webhook log files are rotated.
* **Clean Up Now Button**: Triggers an immediate database cleanup.
* **Old repeats**: Nothing to set. After 30 days, the repeats of an event keep their lines, dates, severity and summary and lose the rest (prompt, surrounding lines, full answer), which takes much less room. The latest occurrence of each event, critical alerts and alerts you gave feedback on stay whole, and statistics do not change.
* **Export Configuration**:
  * *Include history*: Checkbox to export historical logs and chat databases.
  * *Generate Zip Button*: Generates and downloads a ZIP backup of rules, configs, and history.
* **Import Configuration**:
  * *Select Backup File*: Choose a previously exported ZIP file.
  * *Restore Backup Button*: Restores all rules, settings, and histories, overwriting current database entries.

---

## 5. Advanced tab
* **Live log lines**: Number of lines shown in a rule's *Live log* tab.
* **Log file**: LogWatchix's messages are kept across restarts in `data/logs/sentinel.log`, rotated at 5 MB with 3 older files. **Download the log** gives them all as a ZIP. They are also visible with `docker logs`, and they are not part of the configuration export.
* **Debug mode**: Adds the detail of each step and the full prompts and answers of Ollama calls to the log file. Prompts copy lines of your logs, so turn it off once the problem is found.

The **Diagnostics** tab is described in [Infrastructure Diagnostics](../features/diagnostics.md).

---

## 6. Access tab
Optional sign-in to the interface, off by default. Add a passkey or a backup password, then **Turn on sign-in**: the browser that turns it on stays signed in. Each action applies at once; this tab has no field saved on leave. Passkeys need HTTPS under a name, or `localhost`; the tab says when the current address cannot use them. The tab also lists the open sessions and explains the `data/reset-auth` file used when every key is lost. Details in [Sign-in to the interface](../features/sign-in.md).

---

## 7. Docker Setup Configurator
To customize or regenerate your initial docker deployment parameters, use the built-in interactive **[Docker Configurator](../../../docker-setup.html)**. It generates custom `docker-compose.yml` templates pre-configured with the host Systemd journal bridge, custom log folder mounts, and local NVIDIA CUDA GPU accelerated Ollama setup instructions.

