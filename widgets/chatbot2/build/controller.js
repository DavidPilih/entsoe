// CSS widgeta (style.css) z vsemi selektorji pod __ROOT__; vstavi ga tools/chatbot_widget/deploy.py.
var PORTAL_CSS = "\n__ROOT__ .ai-chat-wrapper {\r\n  width: 100%;\r\n  height: 100%;\r\n  position: relative;\r\n  overflow: visible;\r\n  font-family: Arial, Helvetica, sans-serif;\r\n}\n__ROOT__ .ai-floating-btn {\r\n  position: fixed;\r\n\r\n  right: 20px;\r\n  bottom: 20px;\r\n\r\n  width: 62px;\r\n  height: 62px;\r\n\r\n  border: none;\r\n  border-radius: 50%;\r\n\r\n  background: #7C9AC2;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n  justify-content: center;\r\n\r\n  cursor: pointer;\r\n\r\n  box-shadow: 0 5px 18px rgba(0, 0, 0, 0.22);\r\n\r\n  transition:\r\n      transform 0.2s ease,\r\n      box-shadow 0.2s ease;\r\n\r\n  z-index: 1000;\r\n}\n__ROOT__ .ai-floating-btn:hover {\r\n  transform: scale(1.07);\r\n  box-shadow: 0 7px 22px rgba(0, 0, 0, 0.28);\r\n}\n__ROOT__ .ai-floating-btn:active {\r\n  transform: scale(0.95);\r\n}\n__ROOT__ .ai-floating-btn svg {\r\n  width: 34px;\r\n  height: 34px;\r\n  fill: white;\r\n}\n__ROOT__ .chat-modal {\r\n  position: fixed;\r\n\r\n  right: 30px;\r\n  bottom: 100px;\r\n\r\n  width: 300px;\r\n  height: 480px;\r\n\r\n  opacity: 0;\r\n  visibility: hidden;\r\n\r\n  transform: translateY(20px) scale(0.97);\r\n\r\n  transition:\r\n      opacity 0.2s ease,\r\n      transform 0.2s ease,\r\n      visibility 0.2s ease;\r\n\r\n  z-index: 9999;\r\n\r\n  pointer-events: none;\r\n}\n__ROOT__ .chat-modal.open {\r\n  opacity: 1;\r\n  visibility: visible;\r\n\r\n  transform: translateY(0) scale(1);\r\n\r\n  pointer-events: auto;\r\n}\n__ROOT__ .chatbot {\r\n  width: 100%;\r\n  height: 100%;\r\n\r\n  background: white;\r\n\r\n  border-radius: 30px;\r\n\r\n  overflow: hidden;\r\n\r\n  display: flex;\r\n  flex-direction: column;\r\n\r\n  box-shadow:\r\n      0 15px 45px rgba(0, 0, 0, 0.25),\r\n      0 3px 10px rgba(0, 0, 0, 0.08);\r\n}\n__ROOT__ .chat-header {\r\n  height: 75px;\r\n  min-height: 75px;\r\n\r\n  background: #7C9AC2;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n\r\n  padding: 0 15px;\r\n\r\n  color: white;\r\n}\n__ROOT__ .chat-back-btn {\r\n  width: 38px;\r\n  height: 38px;\r\n\r\n  border: none;\r\n  background: transparent;\r\n\r\n  color: white;\r\n\r\n  font-size: 34px;\r\n  line-height: 1;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n  justify-content: center;\r\n\r\n  cursor: pointer;\r\n\r\n  border-radius: 50%;\r\n\r\n  transition: background 0.2s ease;\r\n}\n__ROOT__ .chat-back-btn:hover {\r\n  background: rgba(255, 255, 255, 0.15);\r\n}\n__ROOT__ .chat-header-avatar {\r\n  width: 42px;\r\n  height: 42px;\r\n\r\n  margin-left: 5px;\r\n\r\n  border-radius: 50%;\r\n\r\n  background: white;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n  justify-content: center;\r\n\r\n  flex-shrink: 0;\r\n}\n__ROOT__ .chat-header-avatar svg {\r\n  width: 25px;\r\n  height: 25px;\r\n  fill: #7C9AC2;\r\n}\n__ROOT__ .chat-header-info {\r\n  margin-left: 11px;\r\n  flex: 1;\r\n}\n__ROOT__ .chat-title {\r\n  font-size: 17px;\r\n  font-weight: 600;\r\n}\n__ROOT__ .chat-close-btn {\r\n  width: 38px;\r\n  height: 38px;\r\n\r\n  border: none;\r\n  background: transparent;\r\n\r\n  color: white;\r\n\r\n  font-size: 28px;\r\n  font-weight: 300;\r\n\r\n  cursor: pointer;\r\n\r\n  border-radius: 50%;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n  justify-content: center;\r\n\r\n  transition: background 0.2s ease;\r\n}\n__ROOT__ .chat-close-btn:hover {\r\n  background: rgba(255, 255, 255, 0.15);\r\n}\n__ROOT__ .chat-messages {\r\n  flex: 1;\r\n\r\n  padding: 20px 16px;\r\n\r\n  overflow-y: auto;\r\n\r\n  display: flex;\r\n  flex-direction: column;\r\n\r\n  gap: 15px;\r\n\r\n  background: #f8f9fb;\r\n}\n__ROOT__ .chat-messages::-webkit-scrollbar {\r\n  width: 5px;\r\n}\n__ROOT__ .chat-messages::-webkit-scrollbar-thumb {\r\n  background: #c5ceda;\r\n  border-radius: 10px;\r\n}\n__ROOT__ .message-row {\r\n  display: flex;\r\n  width: 100%;\r\n  align-items: flex-end;\r\n}\n__ROOT__ .ai-row {\r\n  justify-content: flex-start;\r\n}\n__ROOT__ .user-row {\r\n  justify-content: flex-end;\r\n}\n__ROOT__ .message-avatar {\r\n  width: 30px;\r\n  height: 30px;\r\n\r\n  min-width: 30px;\r\n\r\n  border-radius: 50%;\r\n\r\n  background: #7C9AC2;\r\n\r\n  color: white;\r\n\r\n  font-size: 10px;\r\n  font-weight: bold;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n  justify-content: center;\r\n\r\n  margin-right: 8px;\r\n}\n__ROOT__ .message {\r\n  max-width: 75%;\r\n\r\n  padding: 11px 14px;\r\n\r\n  border-radius: 17px;\r\n\r\n  font-size: 14px;\r\n\r\n  line-height: 1.45;\r\n\r\n  word-wrap: break-word;\r\n}\n__ROOT__ .ai-message {\r\n  background: #7C9AC2;\r\n  color: white;\r\n  border-bottom-left-radius: 5px;\r\n}\n__ROOT__ .user-message {\r\n  background: #e5e7eb;\r\n  color: #202124;\r\n  border-bottom-right-radius: 5px;\r\n}\n__ROOT__ .typing-container {\r\n  display: none;\r\n\r\n  align-items: flex-end;\r\n\r\n  padding: 0 16px 10px;\r\n\r\n  background: #f8f9fb;\r\n}\n__ROOT__ .typing-container.show {\r\n  display: flex;\r\n}\n__ROOT__ .typing-message {\r\n  background: #7C9AC2;\r\n\r\n  padding: 10px 13px;\r\n\r\n  border-radius: 17px;\r\n  border-bottom-left-radius: 5px;\r\n\r\n  display: flex;\r\n  gap: 4px;\r\n}\n__ROOT__ .typing-message span {\r\n  width: 5px;\r\n  height: 5px;\r\n\r\n  border-radius: 50%;\r\n\r\n  background: white;\r\n\r\n  animation: typing 1.2s infinite;\r\n}\n__ROOT__ .typing-message span:nth-child(2) {\r\n  animation-delay: 0.15s;\r\n}\n__ROOT__ .typing-message span:nth-child(3) {\r\n  animation-delay: 0.3s;\r\n}\r\n\r\n@keyframes typing {\r\n  0%, 60%, 100% {\r\n    transform: translateY(0);\r\n    opacity: 0.5;\r\n  }\r\n  30% {\r\n    transform: translateY(-4px);\r\n    opacity: 1;\r\n  }\r\n}\n__ROOT__ .chat-input-area {\r\n  padding: 12px;\r\n\r\n  background: white;\r\n\r\n  border-top: 1px solid #e5e7eb;\r\n}\n__ROOT__ .chat-input-wrapper {\r\n  display: flex;\r\n  align-items: flex-end;\r\n\r\n  background: #f1f3f6;\r\n\r\n  border-radius: 22px;\r\n\r\n  padding: 5px 5px 5px 14px;\r\n}\n__ROOT__ .chat-input-wrapper textarea {\r\n  flex: 1;\r\n\r\n  border: none;\r\n  outline: none;\r\n\r\n  resize: none;\r\n\r\n  background: transparent;\r\n\r\n  font-family: inherit;\r\n\r\n  font-size: 14px;\r\n\r\n  line-height: 20px;\r\n\r\n  max-height: 80px;\r\n\r\n  padding: 7px 0;\r\n\r\n  color: #202124;\r\n}\n__ROOT__ .chat-input-wrapper textarea::placeholder {\r\n  color: #8a919b;\r\n}\n__ROOT__ .send-btn {\r\n  width: 38px;\r\n  height: 38px;\r\n\r\n  min-width: 38px;\r\n\r\n  border: none;\r\n  border-radius: 50%;\r\n\r\n  background: #7C9AC2;\r\n\r\n  display: flex;\r\n  align-items: center;\r\n  justify-content: center;\r\n\r\n  cursor: pointer;\r\n\r\n  transition:\r\n      transform 0.15s ease,\r\n      opacity 0.15s ease;\r\n}\n__ROOT__ .send-btn:hover {\r\n  transform: scale(1.06);\r\n}\n__ROOT__ .send-btn:active {\r\n  transform: scale(0.94);\r\n}\n__ROOT__ .send-btn svg {\r\n  width: 19px;\r\n  height: 19px;\r\n  fill: white;\r\n  transform: translateX(-1px);\r\n}\r\n\r\n\r\n\r\n@media (max-width: 500px) {\n__ROOT__ .chat-modal {\r\n      left: auto;\r\n      right: 10px;\r\n      bottom: 76px;\r\n\r\n      width: min(320px, calc(100vw - 20px));\r\n      height: min(460px, calc(100vh - 96px));\r\n      height: min(460px, calc(100dvh - 96px));\r\n  }\n__ROOT__ .chatbot {\r\n      border-radius: 20px;\r\n  }\n__ROOT__ .ai-floating-btn {\r\n      right: 15px;\r\n      bottom: 15px;\r\n      width: 52px;\r\n      height: 52px;\r\n  }\n__ROOT__ .ai-floating-btn svg {\r\n      width: 28px;\r\n      height: 28px;\r\n  }\n__ROOT__ .chat-header {\r\n      height: 58px;\r\n      min-height: 58px;\r\n      padding: 0 10px;\r\n  }\n__ROOT__ .chat-header-avatar {\r\n      width: 34px;\r\n      height: 34px;\r\n  }\n__ROOT__ .chat-header-avatar svg {\r\n      width: 20px;\r\n      height: 20px;\r\n  }\n__ROOT__ .chat-title {\r\n      font-size: 16px;\r\n  }\n__ROOT__ .chat-messages {\r\n      padding: 14px 12px;\r\n      gap: 12px;\r\n  }\n__ROOT__ .chat-input-area {\r\n      padding: 8px;\r\n  }\n__ROOT__ .chat-input-wrapper textarea {\r\n      font-size: 16px;\r\n  }\r\n\r\n}\r\n";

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