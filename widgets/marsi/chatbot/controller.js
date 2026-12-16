self.onInit = function () {


const container = self.ctx.$container[0];

const floatingBtn = container.querySelector('#aiFloatingBtn');
const chatModal = container.querySelector('#chatModal');
const closeBtn = container.querySelector('#chatCloseBtn');
const backBtn = container.querySelector('#chatBackBtn');
const newBtn = container.querySelector('#chatNewBtn');

const sendBtn = container.querySelector('#sendBtn');
const chatInput = container.querySelector('#chatInput');

const chatMessages = container.querySelector('#chatMessages');
const typingContainer = container.querySelector('#typingContainer');


/* =========================
   POGOVOR OSTANE OB MENJAVI ZAVIHKA
   Ob menjavi zavihka TB uniči widget in ustvari novega, zato zgodovino
   in odprtost okna hranimo v sessionStorage (velja do zaprtja zavihka brskalnika).
   ========================= */

const STORE_KEY = 'aiChat_' + ((self.ctx.dashboard && self.ctx.dashboard.dashboardId) ||
    (self.ctx.stateController && self.ctx.stateController.dashboardId) || 'marsi');

function loadStore() {
    try {
        return JSON.parse(sessionStorage.getItem(STORE_KEY)) || { messages: [], open: false };
    } catch (e) {
        return { messages: [], open: false };
    }
}

function saveStore() {
    try {
        sessionStorage.setItem(STORE_KEY, JSON.stringify(store));
    } catch (e) { /* npr. zasebno brskanje – brez shranjevanja */ }
}

const store = loadStore();

// pozdrav iz predloge (prvo sporočilo) – ostane ob novem klepetu
const greetingHtml = chatMessages.innerHTML;

// "+ Novo": pobriše zgodovino (tudi shranjeno v brskalniku) in začne nov klepet
function newChat() {
    store.messages = [];
    store.pendingSince = null;
    saveStore();
    chatMessages.innerHTML = greetingHtml;
    hideTyping();
    chatInput.value = '';
    chatInput.style.height = 'auto';
    if (!isTouchNew()) chatInput.focus();
}

function isTouchNew() {
    return !!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
}


/* =========================
   OPEN / CLOSE
   ========================= */

function openChat() {
    chatModal.classList.add('open');
    store.open = true;
    saveStore();

    setTimeout(function () {
        chatInput.focus();
    }, 250);
}


function closeChat() {
    chatModal.classList.remove('open');
    store.open = false;
    saveStore();
    chatInput.blur();
}


function toggleChat() {
    if (chatModal.classList.contains('open')) {
        closeChat();
    } else {
        openChat();
    }
}


/* =========================
   ADD MESSAGE
   ========================= */

function addMessage(text, type, noSave) {

    if (!noSave) {
        store.messages.push({ text: text, type: type });
        if (type === 'ai') store.pendingSince = null;   // odgovor ali napaka – ne čakamo več
        saveStore();
    }

    const row = document.createElement('div');

    row.className =
        'message-row ' +
        (type === 'user' ? 'user-row' : 'ai-row');


    if (type === 'ai') {

        const avatar = document.createElement('div');

        avatar.className = 'message-avatar';
        avatar.textContent = 'TB';

        row.appendChild(avatar);
    }


    const message = document.createElement('div');

    message.className =
        'message ' +
        (type === 'user'
            ? 'user-message'
            : 'ai-message');


    message.textContent = text;


    row.appendChild(message);

    chatMessages.appendChild(row);


    scrollToBottom();
}


/* =========================
   TYPING
   ========================= */

// Igrivi izrazi med čakanjem na odgovor (menjajo se vsake 2 s)
const TYPING_PHRASES = [
    'Lovim elektrone…', 'Polnim možgane…', 'Prižigam žarnico…', 'Brskam po voltih…', 'Ovijam žice…',
    'Tuhtam na polno moč…', 'Krotim konico…', 'Razvozlavam tarife…', 'Klepetam z baterijo…',
    'Štejem kilovatne ure…', 'Stiskam ampere…', 'Vrtim števec…', 'Mešam sonce in omrežje…',
    'Ogrevam tranzistorje…', 'Polnim odgovor…', 'Prižigam iskrico…'
];
const typingText = container.querySelector('#typingText');
let typingTimer = null;
self.ctx._stopTyping = () => clearInterval(typingTimer);

function nextTypingPhrase() {
    if (!typingText) return;
    let phrase;
    do {
        phrase = TYPING_PHRASES[Math.floor(Math.random() * TYPING_PHRASES.length)];
    } while (phrase === typingText.textContent);
    typingText.textContent = phrase;
}

function showTyping() {

    typingContainer.classList.add('show');
    nextTypingPhrase();
    clearInterval(typingTimer);
    typingTimer = setInterval(nextTypingPhrase, 2000);

    scrollToBottom();
}


function hideTyping() {

    typingContainer.classList.remove('show');
    clearInterval(typingTimer);
    typingTimer = null;
}


/* =========================
   SCROLL
   ========================= */

function scrollToBottom() {

    setTimeout(function () {

        chatMessages.scrollTop =
            chatMessages.scrollHeight;

    }, 20);
}


/* =========================
   SEND MESSAGE
   ========================= */

function sendMessage() {

    const text = chatInput.value.trim();

    if (!text) {
        return;
    }


    // User message
    addMessage(text, 'user');


    // Clear input
    chatInput.value = '';

    chatInput.style.height = 'auto';


    // Show typing
    showTyping();

    // čakamo odgovor – če medtem zamenjaš zavihek, ga novi widget še prikaže
    store.pendingSince = Date.now();
    saveStore();


    const device = getDeviceInfo();

    if (!device || !device.entityId) {
        hideTyping();
        addMessage('Napaka: naprava ni določena na widgetu.', 'ai');
        return;
    }

    // Rule chain pošlje na MQTT .../tb/api/chatbot/{naprava}/req (mqtt-ai.py);
    // odgovor pride kot telemetrija "message" in ga ujame onDataUpdated.
    // Neshranjen osnutek iz grafa Upravljanje (dogodek iqfleks:urnik-osnutek) gre zraven kot kontekst,
    // strnjen na ure: [ura, kW na pragu, R = ročno / A = avtomatika].
    let outgoing = text;
    const draft = window.iqfleksUrnikOsnutek || window.iqfleksUrnikShranjen;
    const savedDraft = !window.iqfleksUrnikOsnutek && !!window.iqfleksUrnikShranjen;
    if (draft && Array.isArray(draft.vnosi) && draft.vnosi.length) {
        const hours = [];
        draft.vnosi.forEach(function (v) {
            const d = new Date(v.ts);
            if (d.getMinutes() !== 0) return;
            hours.push(('0' + d.getHours()).slice(-2) + ':00 ' + v.kw + (v.rocno ? ' R' : ' A')
                + (!savedDraft && v.shranjeno === false ? ' N' : ''));
        });
        // po uspešnem Shrani (dogodek iqfleks:urnik-shranjen) je urnik v grafu shranjen
        outgoing += '\n\n[' + (savedDraft ? 'SHRANJEN URNIK V GRAFU (vse ure so shranjene)' : 'NESHRANJEN OSNUTEK URNIKA V GRAFU')
            + ', naprava ' + (draft.naprava || device.entityName)
            + ', dan ' + (draft.datum || '?') + ', enota ' + (draft.enota || 'kW na pragu (0–186)')
            + ', R = narisal uporabnik, A = avtomatika' + (savedDraft ? '' : ', N = še ni shranjeno') + ']\n' + hours.join('; ');
    }

    self.ctx.http.post(
        '/api/rule-engine/DEVICE/' + device.entityId + '/15000',
        { message: outgoing, sender: 'chatbot', deviceName: device.entityName }
    ).subscribe(
        function (response) {
            if (!response || response.success !== true) {
                hideTyping();
                addMessage('Napaka: sporočilo ni bilo potrjeno.', 'ai');
            }
        },
        function (error) {
            hideTyping();
            addMessage('Napaka pri pošiljanju sporočila (' + error.status + ').', 'ai');
        }
    );
}


/* =========================
   NAPRAVA IZ DATASOURCE
   ========================= */

function getDeviceInfo() {
    const ds = (self.ctx.datasources || [])[0];
    if (!ds || !ds.entityId) {
        return null;
    }
    return { entityId: ds.entityId, entityName: ds.entityName };
}


/* =========================
   ODGOVOR (telemetrija "message")
   ========================= */

let lastMessageTs = null;
let firstLoad = true;

self.onDataUpdated = function () {
    (self.ctx.data || []).forEach(function (item) {
        if (item.dataKey && item.dataKey.name === 'message' && item.data && item.data.length) {
            const latest = item.data[item.data.length - 1];
            if (latest[0] !== lastMessageTs) {
                lastMessageTs = latest[0];
                // ob nalaganju pokažemo samo odgovor, ki je prišel po zadnjem vprašanju
                // (npr. med menjavo zavihka), starejših ne
                const waited = store.pendingSince && latest[0] > store.pendingSince - 2000;
                if (!firstLoad || waited) {
                    hideTyping();
                    store.pendingSince = null;
                    handleAnswer(String(latest[1] == null ? '' : latest[1]));
                }
            }
        }
    });
    firstLoad = false;
};


/* =========================
   KOMUNIKACIJA Z GRAFOM URNIKA (dogodki na window)
   - graf -> klepet: 'iqfleks:urnik-osnutek', detail {naprava, datum, enota, vnosi:[{ts, kw, rocno}]}
     (96 × 15 min); graf ga hrani tudi v window.iqfleksUrnikOsnutek.
   - graf -> klepet: 'iqfleks:urnik-shranjen' po uspešnem Shrani (detail kot osnutek; oznaka shranjeno).
   - klepet -> graf: 'iqfleks:predlog-urnika', detail {naprava, vnosi:[{od, do, kw}], opis}
     (od/do v ms, do izključno; kw = moč iz omrežja na pragu 0–186; null = avtomatika).
     Graf predlog nariše kot neshranjene ure; shrani uporabnik v grafu.
   ========================= */

const PROPOSAL_MARK = '[[PREDLOG]]';

function handleAnswer(raw) {
    const at = raw.indexOf(PROPOSAL_MARK);
    if (at < 0) {
        addMessage(raw, 'ai');
        return;
    }
    const text = raw.slice(0, at).trim();
    if (text) addMessage(text, 'ai');
    let proposal = null;
    try {
        proposal = JSON.parse(raw.slice(at + PROPOSAL_MARK.length));
    } catch (e) {
        console.error('Neveljaven predlog urnika:', e);
        return;
    }
    // predlog obdobja dopusta -> zavihek Režimi (doda neshranjeno obdobje, shrani uporabnik)
    if (proposal && proposal.dopust && proposal.dopust.od && proposal.dopust.do) {
        window.iqfleksPredlogDopusta = proposal.dopust;
        window.dispatchEvent(new CustomEvent('iqfleks:predlog-dopusta', { detail: proposal.dopust }));
        if (!text) addMessage('Predlog obdobja je dodan v zavihku Režimi (še ni shranjen). Preglej ga in pritisni Shrani.', 'ai');  // AI je to že povedal
    }
    if (proposal && Array.isArray(proposal.vnosi) && proposal.vnosi.length) {
        window.iqfleksPredlogUrnika = proposal;
        window.dispatchEvent(new CustomEvent('iqfleks:predlog-urnika', { detail: proposal }));
        if (!text) addMessage('Predlog je narisan v grafu urnika (še ni shranjen). Preglej ga in pritisni Shrani.', 'ai');  // AI je to že povedal
    }
}

function onDraft(event) {
    window.iqfleksUrnikOsnutek = event.detail || null;
}
// graf -> klepet: 'iqfleks:urnik-shranjen' po uspešnem Shrani, detail = urnik kot pri osnutku (lahko prazen).
// Urnik označimo kot shranjen, da ga AI ne komentira kot "neshranjenega". Naslednji
// 'iqfleks:urnik-osnutek' (nova sprememba) oznako spet odstrani, razen če ima shranjeno: true.
function onSaved(event) {
    const det = (event.detail && event.detail.vnosi) ? event.detail : (window.iqfleksUrnikShranjen || window.iqfleksUrnikOsnutek);
    if (det) {
        det.shranjeno = true;
        window.iqfleksUrnikShranjen = det;
    }
    window.iqfleksUrnikOsnutek = null;
}
window.addEventListener('iqfleks:urnik-osnutek', onDraft);
window.addEventListener('iqfleks:urnik-shranjen', onSaved);
self.ctx._removeDraftListener = function () {
    window.removeEventListener('iqfleks:urnik-osnutek', onDraft);
    window.removeEventListener('iqfleks:urnik-shranjen', onSaved);
};


/* =========================
   EVENTS
   ========================= */

// Gumb odpre okno; če je okno že odprto, ga ponoven klik zapre.
floatingBtn.addEventListener(
    'click',
    toggleChat
);


closeBtn.addEventListener(
    'click',
    closeChat
);


newBtn.addEventListener(
    'click',
    newChat
);


backBtn.addEventListener(
    'click',
    closeChat
);


sendBtn.addEventListener(
    'click',
    sendMessage
);


/* =========================
   ENTER
   ========================= */

chatInput.addEventListener(
    'keydown',
    function (event) {

        if (
            event.key === 'Enter' &&
            !event.shiftKey
        ) {

            event.preventDefault();

            sendMessage();
        }
    }
);


/* =========================
   AUTO RESIZE TEXTAREA
   ========================= */

chatInput.addEventListener(
    'input',
    function () {

        this.style.height = 'auto';

        this.style.height =
            Math.min(this.scrollHeight, 80) +
            'px';
    }
);


/* =========================
   CLOSE WITH ESC
   ========================= */

document.addEventListener(
    'keydown',
    function (event) {

        if (
            event.key === 'Escape' &&
            chatModal.classList.contains('open')
        ) {

            closeChat();
        }
    }
);


/* =========================
   OBNOVI POGOVOR IZ PREJŠNJEGA ZAVIHKA
   ========================= */

store.messages.forEach(function (m) {
    addMessage(m.text, m.type, true);
});

if (store.open) {
    chatModal.classList.add('open');
}

// odgovor še ni prišel (največ 2 min nazaj) → spet pokaži "tipkanje"
if (store.pendingSince && Date.now() - store.pendingSince < 120000) {
    showTyping();
}


/* =========================
   PUBLIC FUNCTIONS
   ========================= */

self.chatbot = {

    open: openChat,

    close: closeChat,

    toggle: toggleChat,

    addMessage: addMessage

};


};

self.onDestroy = function () {


// ThingsBoard sam odstrani widget DOM; odstranimo le poslušalca dogodkov grafa.
if (self.ctx && self.ctx._stopTyping) {
    self.ctx._stopTyping();
}
if (self.ctx && self.ctx._removeDraftListener) {
    self.ctx._removeDraftListener();
}


};
