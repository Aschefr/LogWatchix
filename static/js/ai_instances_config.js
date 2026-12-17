// Instances IA (Configuration › Ollama) : la liste des serveurs, l'instance des analyses, leurs secours et le modèle
// du Log chat. Les choix désignent une ligne de la liste (data-id) : changer l'adresse d'une instance les emporte.
// Enregistrement : config.js appelle aiSaveData() pour compléter les données envoyées.

const AI = { seq: 0, loaded: false, models: {} };  // models : adresse en minuscules -> [modèles] | null (injoignable)

function aiNormUrl(value) {
    let url = (value || '').trim().replace(/\/+$/, '');
    for (const suffix of ['/api/generate', '/api/chat', '/api']) {
        if (url.toLowerCase().endsWith(suffix)) url = url.slice(0, -suffix.length);
    }
    return url;
}

function aiHost(url) {
    try { return new URL(url).hostname || url; } catch (e) { return url; }
}

function aiRows() { return [...document.querySelectorAll('#ai-instances .ai-instance')]; }

function aiRow(id) { return document.querySelector(`#ai-instances .ai-instance[data-id="${id}"]`); }

function aiUrl(id) {
    const row = aiRow(id);
    return row ? aiNormUrl(row.querySelector('.ai-instance-url').value) : '';
}

function aiName(row) {
    const url = aiNormUrl(row.querySelector('.ai-instance-url').value);
    return row.querySelector('.ai-instance-name').value.trim() || aiHost(url) || cfgT('config.ai_instance_new', 'Nouvelle instance');
}

function aiIdOf(url) {
    const key = aiNormUrl(url).toLowerCase();
    const row = aiRows().find(r => aiNormUrl(r.querySelector('.ai-instance-url').value).toLowerCase() === key);
    return row ? row.dataset.id : '';
}

function aiModelsOf(id) {
    const url = aiUrl(id);
    return url ? AI.models[url.toLowerCase()] : undefined;
}

function aiAddRow(instance, focus) {
    const id = `i${++AI.seq}`;
    const row = document.createElement('div');
    row.className = 'ai-instance';
    row.setAttribute('role', 'listitem');
    row.dataset.id = id;
    row.innerHTML = `
        <input type="text" class="ai-instance-name" maxlength="60" data-no-save>
        <input type="text" class="ai-instance-url mono" spellcheck="false" data-no-save placeholder="http://192.168.1.10:11434">
        <button type="button" class="btn btn-secondary btn-sm ai-instance-remove">×</button>
        <span class="ai-instance-state"><span class="rp-dot rp-dot--idle"></span><span class="ai-instance-state-text"></span></span>`;
    const name = row.querySelector('.ai-instance-name');
    const url = row.querySelector('.ai-instance-url');
    name.value = instance.name || '';
    url.value = instance.url || '';
    name.setAttribute('aria-label', cfgT('config.ai_instance_name', "Nom de l'instance"));
    name.placeholder = cfgT('config.ai_instance_name', "Nom de l'instance");
    url.setAttribute('aria-label', cfgT('config.ai_instance_url', 'Adresse du serveur Ollama'));
    name.addEventListener('change', () => { aiRefresh(); queueSave(name); });
    url.addEventListener('change', () => {
        url.value = aiNormUrl(url.value);
        aiRefresh();
        queueSave(url);
    });
    row.querySelector('.ai-instance-remove').addEventListener('click', () => aiRemoveRow(row));
    document.getElementById('ai-instances').append(row);
    if (focus) url.focus();
    return id;
}

function aiRemoveRow(row) {
    const id = row.dataset.id;
    if (document.getElementById('ollama-instance').value === id) return;
    document.querySelectorAll('#ollama-fallbacks .ai-fallback').forEach(fb => {
        if (fb.querySelector('.ai-fb-instance').value === id) fb.remove();
    });
    const chat = document.getElementById('chat-ollama-model');
    if (chat.value.split('|')[0] === id) chat.value = '';
    row.remove();
    aiRefresh();
    queueSave(document.getElementById('ai-instance-add'));
}

function aiAddFallback(fallback) {
    const row = document.createElement('div');
    row.className = 'ai-fallback';
    row.setAttribute('role', 'listitem');
    row.innerHTML = `
        <select class="ai-fb-instance" data-no-save></select>
        <select class="ai-fb-model" data-no-save></select>
        <button type="button" class="btn btn-secondary btn-sm ai-fb-remove">×</button>`;
    const inst = row.querySelector('.ai-fb-instance');
    const model = row.querySelector('.ai-fb-model');
    inst.setAttribute('aria-label', cfgT('config.ollama_instance', 'Instance'));
    model.setAttribute('aria-label', cfgT('config.ollama_model', 'Modèle'));
    row.querySelector('.ai-fb-remove').setAttribute('aria-label', cfgT('config.ollama_fallback_remove', 'Retirer ce secours'));
    row.dataset.model = fallback.model || '';
    row.dataset.instance = fallback.id || '';
    inst.addEventListener('change', () => { row.dataset.instance = inst.value; row.dataset.model = ''; aiRefresh(); queueSave(inst); });
    model.addEventListener('change', () => { row.dataset.model = model.value; queueSave(model); });
    row.querySelector('.ai-fb-remove').addEventListener('click', () => { row.remove(); queueSave(document.getElementById('ollama-fallback-add')); });
    document.getElementById('ollama-fallbacks').append(row);
    return row;
}

function aiInstanceOptions(selected) {
    return aiRows().filter(r => aiNormUrl(r.querySelector('.ai-instance-url').value)).map(r =>
        `<option value="${r.dataset.id}"${r.dataset.id === selected ? ' selected' : ''}>${escapeHtml(aiName(r))}</option>`).join('');
}

function aiModelOptions(models, current, extraFirst) {
    const list = models || [];
    const opts = list.map(m => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`);
    if (current && !list.includes(current)) {
        const label = models === null
            ? cfgT('config.ai_model_unreachable', '{model} (instance injoignable)', { model: current })
            : cfgT('config.chat_model_absent', '{model} (absent de ce serveur)', { model: current });
        opts.unshift(`<option value="${escapeHtml(current)}">${escapeHtml(label)}</option>`);
    }
    if (extraFirst) opts.unshift(extraFirst);
    return opts.join('');
}

/** Redessine tout ce qui dépend de la liste : état des lignes, instance des analyses, secours, modèle du chat. */
function aiRefresh() {
    const analysis = document.getElementById('ollama-instance');
    aiRows().forEach(row => {
        const url = aiNormUrl(row.querySelector('.ai-instance-url').value);
        const models = url ? AI.models[url.toLowerCase()] : undefined;
        const [tone, text] = !url ? ['idle', cfgT('config.ai_instance_no_url', 'Adresse à saisir')]
            : models === undefined ? ['idle', cfgT('config.status_checking', 'Vérification…')]
            : models === null ? ['alert', cfgT('config.status_ollama_down', 'Injoignable')]
            : ['ok', cfgT('config.ai_instance_models', '{n} modèle(s)', { n: models.length })];
        row.querySelector('.rp-dot').className = `rp-dot rp-dot--${tone}`;
        row.querySelector('.ai-instance-state-text').textContent = text;
        const remove = row.querySelector('.ai-instance-remove');
        const used = analysis.value === row.dataset.id;
        remove.disabled = used;
        const label = used ? cfgT('config.ai_instance_in_use', 'Utilisée par les analyses : choisis-en une autre avant de la retirer')
            : cfgT('config.ai_instance_remove', 'Retirer cette instance');
        remove.title = label;
        remove.setAttribute('aria-label', label);
    });

    const current = analysis.value;
    analysis.innerHTML = aiInstanceOptions(current);
    if (current && aiRow(current)) analysis.value = current;

    document.querySelectorAll('#ollama-fallbacks .ai-fallback').forEach(fb => {
        const inst = fb.querySelector('.ai-fb-instance');
        const id = fb.dataset.instance && aiRow(fb.dataset.instance) ? fb.dataset.instance : (aiRows()[0]?.dataset.id || '');
        inst.innerHTML = aiInstanceOptions(id);
        inst.value = id;
        fb.dataset.instance = id;
        const models = aiModelsOf(id);
        const model = fb.querySelector('.ai-fb-model');
        // Nouveau secours : le même modèle que les analyses s'il est installé là, sinon le premier de la liste
        if (!fb.dataset.model && models && models.length) {
            fb.dataset.model = models.includes(window.__desiredOllamaModel) ? window.__desiredOllamaModel : models[0];
        }
        model.innerHTML = aiModelOptions(models, fb.dataset.model);
        model.value = fb.dataset.model;
    });

    const chat = document.getElementById('chat-ollama-model');
    const chosen = chat.dataset.choice || '';
    const analysisModel = window.__desiredOllamaModel || '';
    const analysisRow = aiRow(current);
    const same = cfgT('config.chat_model_same', 'Comme les analyses ({model})',
        { model: analysisRow ? `${analysisModel} · ${aiName(analysisRow)}` : analysisModel });
    const groups = [`<option value="">${escapeHtml(same)}</option>`];
    aiRows().filter(r => aiNormUrl(r.querySelector('.ai-instance-url').value)).forEach(r => {
        const models = AI.models[aiUrl(r.dataset.id).toLowerCase()];
        const [chosenId, chosenModel] = chosen.split('|');
        const keep = chosenId === r.dataset.id ? chosenModel : '';
        let opts = (models || []).map(m => `<option value="${r.dataset.id}|${escapeHtml(m)}">${escapeHtml(m)}</option>`).join('');
        if (keep && !(models || []).includes(keep)) {
            opts = `<option value="${r.dataset.id}|${escapeHtml(keep)}">${escapeHtml(cfgT('config.chat_model_absent', '{model} (absent de ce serveur)', { model: keep }))}</option>` + opts;
        }
        if (!opts) opts = `<option disabled>${escapeHtml(models === null ? cfgT('config.status_ollama_down', 'Injoignable') : cfgT('config.ai_instance_no_models', 'Aucun modèle'))}</option>`;
        groups.push(`<optgroup label="${escapeHtml(aiName(r))}">${opts}</optgroup>`);
    });
    chat.innerHTML = groups.join('');
    chat.value = aiRow(chosen.split('|')[0]) ? chosen : '';
    chat.dataset.choice = chat.value;
}

/** Lit les instances et leurs modèles. Au premier appel, construit la liste et les choix enregistrés. */
async function aiLoad() {
    let res;
    try { res = await apiFetch('/api/config/ai-instances'); } catch (e) { return; }
    AI.models = {};
    (res.instances || []).forEach(i => { AI.models[aiNormUrl(i.url).toLowerCase()] = i.models; });
    if (!AI.loaded) {
        (res.instances || []).forEach(i => aiAddRow(i));
        aiRefresh();
        document.getElementById('ollama-instance').value = aiIdOf(res.ollama_url);
        (res.ollama_fallbacks || []).forEach(f => aiAddFallback({ id: aiIdOf(f.url), model: f.model }));
        const chat = document.getElementById('chat-ollama-model');
        // Serveur du chat sans modèle (réglage de la 1.20.0) : le modèle des analyses, sur ce serveur-là
        const chatModel = res.chat_ollama_model || (res.chat_ollama_url ? res.ollama_model : '');
        chat.dataset.choice = chatModel ? `${aiIdOf(res.chat_ollama_url || res.ollama_url)}|${chatModel}` : '';
        chat.dataset.loaded = 'true';
        AI.loaded = true;
    } else {
        // Les secours enregistrés font foi : celui qui est devenu le modèle des analyses, ou dont l'instance est partie, disparaît
        document.getElementById('ollama-fallbacks').innerHTML = '';
        (res.ollama_fallbacks || []).forEach(f => aiAddFallback({ id: aiIdOf(f.url), model: f.model }));
    }
    aiRefresh();
}

/** Complète les données enregistrées. Avant le premier chargement, rien de la liste n'est envoyé. */
function aiSaveData(data) {
    if (!AI.loaded) return;
    data.ai_instances = aiRows().map(r => ({
        name: r.querySelector('.ai-instance-name').value.trim(),
        url: aiNormUrl(r.querySelector('.ai-instance-url').value),
    })).filter(i => i.url);
    const analysisUrl = aiUrl(document.getElementById('ollama-instance').value);
    if (analysisUrl) data.ollama_url = analysisUrl;
    data.ollama_fallbacks = [...document.querySelectorAll('#ollama-fallbacks .ai-fallback')]
        .map(fb => ({ url: aiUrl(fb.dataset.instance), model: fb.dataset.model }))
        .filter(f => f.url && f.model);
    const [id, model] = (document.getElementById('chat-ollama-model').value || '').split('|');
    data.chat_ollama_url = model ? aiUrl(id) : '';
    data.chat_ollama_model = model || '';
}

/** Après un enregistrement venu de la liste ou d'un choix : les modèles et les états sont relus. */
function aiAfterSave(input) {
    if (input.closest('#ai-instances') || input.id === 'ai-instance-add' || input.id === 'ollama-instance') aiLoad();
    if (input.id === 'ollama-instance') setupOllamaModelSelect();
}

function aiSetup() {
    document.getElementById('ai-instance-add').addEventListener('click', () => {
        aiAddRow({ name: '', url: '' }, true);
        aiRefresh();
    });
    document.getElementById('ollama-fallback-add').addEventListener('click', () => {
        const others = aiRows().filter(r => r.dataset.id !== document.getElementById('ollama-instance').value
            && aiNormUrl(r.querySelector('.ai-instance-url').value));
        const id = (others[0] || aiRows()[0])?.dataset.id || '';
        const row = aiAddFallback({ id, model: '' });
        aiRefresh();
        row.querySelector('.ai-fb-model').focus();
        queueSave(document.getElementById('ollama-fallback-add'));
    });
    // Autre instance pour les analyses : son modèle est choisi dans sa propre liste avant l'enregistrement
    const analysis = document.getElementById('ollama-instance');
    analysis.addEventListener('change', () => {
        const models = aiModelsOf(analysis.value) || [];
        const select = document.getElementById('ollama-model');
        const custom = document.getElementById('ollama-model-custom');
        const current = select.value === '__custom__' ? custom.value : select.value;
        const model = models.includes(current) || !models.length ? current : models[0];
        window.__desiredOllamaModel = model;
        select.innerHTML = aiModelOptions(models, model);
        select.value = model;
        document.getElementById('ollama-model-custom-group').classList.add('hidden');
        aiRefresh();
        queueSave(analysis);
    });
    const chat = document.getElementById('chat-ollama-model');
    chat.addEventListener('change', () => { chat.dataset.choice = chat.value; queueSave(chat); });
    aiLoad();
}
