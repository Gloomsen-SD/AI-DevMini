const h1 = document.getElementById('h1');
const m1 = document.getElementById('m1');
const s1 = document.getElementById('s1');
const dateEl = document.getElementById('date');

function pad(n) { return String(n).padStart(2, '0'); }

function setDigit(el, value) {
  if (el.textContent === value) return;
  el.classList.add('morph');
  setTimeout(() => {
    el.textContent = value;
    el.classList.remove('morph');
  }, 180);
}

function updateTime() {
  const now = new Date();
  setDigit(h1, pad(now.getHours()));
  setDigit(m1, pad(now.getMinutes()));
  setDigit(s1, pad(now.getSeconds()));
  dateEl.textContent = now.toLocaleDateString('de-DE', {
    weekday: 'long', year: 'numeric', month: 'long', day: 'numeric'
  });
}

updateTime();
setInterval(updateTime, 1000);
