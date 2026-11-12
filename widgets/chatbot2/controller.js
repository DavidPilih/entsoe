// CSS widgeta (style.css) z vsemi selektorji pod __ROOT__; vstavi ga tools/chatbot_widget/deploy.py.
var PORTAL_CSS = '/*__PORTAL_CSS__*/';

self.onInit = function () {

    // Gumb in okno klepeta premaknemo v <body> ("portal"). Widget je na dashboardu velik samo 1×1;
    // na telefonu (mobilna postavitev TB) ga je zato starševski element obrezal oziroma zamaknil,
    // position: fixed pa ni bil vezan na zaslon – okno se ni odprlo. V <body> to ne more več vplivati.
    // CSS iz zavihka CSS v TB velja samo znotraj widgeta, zato ga ponovno vstavimo pod id portala.
    const portal = document.createElement('div');
    portal.id = 'aiChatPortal' + Math.random().toString(36).slice(2, 8);
    const portalStyle = document.createElement('style');
    portalStyle.textContent = PORTAL_CSS.split('__ROOT__').join('#' + portal.id);
    portal.appendChild(portalStyle);
    portal.appendChild(self.ctx.$container[0].querySelector('.ai-chat-wrapper'));
    document.body.appendChild(portal);
    self.ctx._aiChatPortal = portal;

    const container = portal;

    const floatingBtn = container.querySelector('#aiFloatingBtn');
    const chatModal = container.querySelector('#chatModal');
    const closeBtn = container.querySelector('#chatCloseBtn');
    const backBtn = container.querySelector('#chatBackBtn');

    const sendBtn = container.querySelector('#sendBtn');
    const chatInput = container.querySelector('#chatInput');

    const chatMessages = container.querySelector('#chatMessages');
    const typingContainer = container.querySelector('#typingContainer');

    // Sledimo zadnjemu videnemu timestampu na "message" ključu
    let lastMessageTs = null;
    let firstLoad = true;


    // Na telefonu (dotik) polja ne fokusiramo samodejno: odprla bi se tipkovnica in
    // brskalnik bi stran povečal/premaknil, še preden uporabnik sploh želi pisati.
    const isTouch = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;

    function openChat() {
        chatModal.classList.add('open');
        if (isTouch) return;
        setTimeout(function () {
            chatInput.focus();
        }, 250);
    }

    function closeChat() {
        chatModal.classList.remove('open');
        chatInput.blur();
    }

    function toggleChat() {
        if (chatModal.classList.contains('open')) {
            closeChat();
        } else {
            openChat();
        }
    }


    function addMessage(text, type) {

        const row = document.createElement('div');

        row.className =
            'message-row ' +
            (type === 'user' ? 'user-row' : 'ai-row');

        if (type === 'ai') {
            const avatar = document.createElement('div');
            avatar.className = 'message-avatar';
            avatar.textContent = 'AI';
            row.appendChild(avatar);
        }

        const message = document.createElement('div');

        message.className =
            'message ' +
            (type === 'user' ? 'user-message' : 'ai-message');

        message.textContent = text;

        row.appendChild(message);
        chatMessages.appendChild(row);

        scrollToBottom();
    }


    function showTyping() {
        typingContainer.classList.add('show');
        scrollToBottom();
    }

    function hideTyping() {
        typingContainer.classList.remove('show');
    }


    function scrollToBottom() {
        setTimeout(function () {
            chatMessages.scrollTop = chatMessages.scrollHeight;
        }, 20);
    }


    /* =========================
       GET DEVICE INFO FROM DATASOURCE
       ========================= */

    function getDeviceInfo() {

        if (!self.ctx.datasources || !self.ctx.datasources.length) {
            return null;
        }

        const ds = self.ctx.datasources[0];

        return {
            entityId: ds.entityId,
            entityName: ds.entityName,
            entityType: ds.entityType
        };
    }


    /* =========================
       SEND MESSAGE (REST -> Rule Engine)
       ========================= */

    function sendMessage() {

        const text = chatInput.value.trim();

        if (!text) {
            return;
        }

        addMessage(text, 'user');

        chatInput.value = '';
        chatInput.style.height = 'auto';

        showTyping();

        const device = getDeviceInfo();

        if (!device || !device.entityId) {
            hideTyping();
            addMessage('Napaka: naprava ni določena na widgetu.', 'ai');
            console.error('Manjka datasource / entityId na widgetu.');
            return;
        }

        const payload = {
            message: text,
            sender: 'chatbot',
            deviceName: device.entityName
        };

        self.ctx.http.post(
            '/api/rule-engine/DEVICE/' + device.entityId + '/15000',
            payload
        ).subscribe(
            function (response) {

                if (!response || response.success !== true) {
                    hideTyping();
                    console.error('Rule chain ni potrdil sporočila:', response);
                    addMessage('Napaka: sporočilo ni bilo potrjeno.', 'ai');
                    return;
                }

                // success === true -> samo potrditev, da je šlo v rule engine.
                // Dejanski odgovor pride kasneje preko posodobitve "message" telemetrije,
                // ujame ga onDataUpdated spodaj.
            },
            function (error) {
                hideTyping();
                console.error('Napaka pri pošiljanju:', error.status, error.error);
                addMessage(
                    'Napaka pri pošiljanju sporočila (' + error.status + ').',
                    'ai'
                );
            }
        );
    }


    /* =========================
       ODGOVOR PRIDE PREKO POSODOBITVE TELEMETRIJE "message"
       ========================= */

    self.onDataUpdated = function () {

        if (!self.ctx.data || !self.ctx.data.length) {
            return;
        }

        self.ctx.data.forEach(function (dataItem) {

            if (
                dataItem.dataKey &&
                dataItem.dataKey.name === 'message' &&
                dataItem.data &&
                dataItem.data.length
            ) {

                const latest = dataItem.data[dataItem.data.length - 1];
                const ts = latest[0];
                const value = latest[1];

                if (ts !== lastMessageTs) {

                    lastMessageTs = ts;

                    // Prvi klic ob nalaganju widgeta samo zabeleži obstoječo vrednost,
                    // ne prikaže je kot nov AI odgovor
                    if (!firstLoad) {
                        hideTyping();
                        addMessage(value, 'ai');
                    }
                }
            }
        });

        firstLoad = false;
    };


    /* =========================
       EVENTS
       ========================= */

    floatingBtn.addEventListener('click', openChat);
    closeBtn.addEventListener('click', closeChat);
    backBtn.addEventListener('click', closeChat);
    sendBtn.addEventListener('click', sendMessage);

    chatInput.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' && !event.shiftKey) {
            event.preventDefault();
            sendMessage();
        }
    });

    chatInput.addEventListener('input', function () {
        this.style.height = 'auto';
        this.style.height = Math.min(this.scrollHeight, 80) + 'px';
    });

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && chatModal.classList.contains('open')) {
            closeChat();
        }
    });


    self.chatbot = {
        open: openChat,
        close: closeChat,
        toggle: toggleChat,
        addMessage: addMessage
    };
};

self.onDestroy = function () {
    // portal je v <body>, zato ga ob zapiranju dashboarda odstranimo sami
    if (self.ctx._aiChatPortal) self.ctx._aiChatPortal.remove();
    self.ctx._aiChatPortal = null;
};