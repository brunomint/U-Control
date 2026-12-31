const timerEl = document.getElementById('timer');
const labelEl = document.getElementById('label');
const socket = io.connect(window.location.protocol + '//' + window.location.host);
let intervalId = null;
let endTs = null;
// Quando vem um texto final (ex.: "Feliz Ano Novo, 2027!"), a tela entra em
// "modo virada": formato com horas, segundos gigantes no último minuto e
// comemoração com confete no zero. Vazio = cronômetro comum.
let finalText = '';

function pad(n) {
    return String(n).padStart(2, '0');
}

function render(ms) {
    const total = Math.max(0, ms);
    if (finalText) {
        if (total <= 60000) {
            // último minuto: só o número dos segundos, gigante (10, 9, 8...).
            // Nos últimos 10s fica vermelho (classe last-ten).
            timerEl.classList.remove('final-stretch');
            timerEl.classList.add('big-seconds');
            timerEl.classList.toggle('last-ten', total <= 10000);
            timerEl.textContent = String(Math.ceil(total / 1000));
            return;
        }
        timerEl.classList.remove('big-seconds', 'last-ten');
        // últimos 15 min: número dourado com brilho (sinaliza a reta final)
        timerEl.classList.toggle('final-stretch', total <= 900000);
        const h = Math.floor(total / 3600000);
        const m = Math.floor((total % 3600000) / 60000);
        const s = Math.floor((total % 60000) / 1000);
        timerEl.textContent = h > 0 ? h + ':' + pad(m) + ':' + pad(s) : pad(m) + ':' + pad(s);
        return;
    }
    // modo comum (inalterado): MM:SS
    const m = Math.floor(total / 60000);
    const s = Math.floor((total % 60000) / 1000);
    timerEl.textContent = pad(m) + ':' + pad(s);
}

function spawnConfetti() {
    if (document.getElementById('confetti')) return;
    const box = document.createElement('div');
    box.id = 'confetti';
    const cores = ['#ffd700', '#ff4d6d', '#4dd0e1', '#9b5de5', '#f8f9fa', '#ff9e00'];
    for (let i = 0; i < 60; i++) {
        const p = document.createElement('span');
        p.className = 'confetti-piece';
        p.style.left = Math.random() * 100 + 'vw';
        p.style.background = cores[i % cores.length];
        p.style.animationDelay = (Math.random() * 4).toFixed(2) + 's';
        p.style.animationDuration = (3 + Math.random() * 3).toFixed(2) + 's';
        box.appendChild(p);
    }
    document.body.appendChild(box);
}

function clearConfetti() {
    const box = document.getElementById('confetti');
    if (box) box.remove();
}

function celebrate() {
    labelEl.textContent = '';
    timerEl.classList.remove('finished', 'big-seconds', 'last-ten', 'final-stretch');
    timerEl.classList.add('celebrate');
    timerEl.textContent = finalText;
    spawnConfetti();
}

function tick() {
    const remaining = endTs - Date.now();
    render(remaining);
    if (remaining <= 0) {
        clearInterval(intervalId);
        intervalId = null;
        if (finalText) {
            celebrate();
        } else {
            timerEl.textContent = '00:00';
            timerEl.classList.add('finished');
        }
    }
}

function resetVisual() {
    timerEl.classList.remove('finished', 'celebrate', 'big-seconds', 'last-ten', 'final-stretch');
    clearConfetti();
}

socket.on('countdown_start', function(data) {
    endTs = data.end_timestamp;
    finalText = data.final_text || '';
    labelEl.textContent = data.label || '';
    resetVisual();
    clearInterval(intervalId);
    intervalId = setInterval(tick, 250);
    tick();
});

socket.on('countdown_pause', function(data) {
    clearInterval(intervalId);
    intervalId = null;
    render(data.remaining_ms);
});

socket.on('countdown_resume', function(data) {
    endTs = data.end_timestamp;
    clearInterval(intervalId);
    intervalId = setInterval(tick, 250);
    tick();
});

socket.on('countdown_reset', function() {
    clearInterval(intervalId);
    intervalId = null;
    endTs = null;
    finalText = '';
    labelEl.textContent = '';
    resetVisual();
    timerEl.textContent = '--:--';
});

// Recupera estado ao carregar (ex: monitor recarregado durante um timer ativo)
fetch('/api/countdown/state')
    .then(function(r) { return r.json(); })
    .then(function(state) {
        finalText = state.final_text || '';
        if (state.active && !state.paused && state.end_timestamp) {
            endTs = state.end_timestamp;
            labelEl.textContent = state.label || '';
            resetVisual();
            intervalId = setInterval(tick, 250);
            tick();
        } else if (state.active && state.paused && state.paused_remaining != null) {
            labelEl.textContent = state.label || '';
            render(state.paused_remaining);
        }
    })
    .catch(function() {});
