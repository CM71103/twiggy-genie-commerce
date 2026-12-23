const tracking = new Map();
const orderLabels = {
  PLACED: 'Order placed',
  ACCEPTED: 'Restaurant accepted your order',
  PREPARING: 'Your meal is being prepared',
  OUT_FOR_DELIVERY: 'Your meal is out for delivery',
  DELIVERED: 'Your order was delivered',
  CANCELLED: 'Order cancelled'
};
const terminalStatuses = new Set(['DELIVERED', 'CANCELLED']);
let sharedPoll;
let activeInvite = null;

function updateOrderList(id, active) {
  const ids = new Set(JSON.parse(sessionStorage.getItem('twiggyActiveOrders') || '[]'));
  if (active) ids.add(id);
  else ids.delete(id);
  sessionStorage.setItem('twiggyActiveOrders', JSON.stringify([...ids].slice(-10)));
}

async function watchOrder(id) {
  if (!token || tracking.has(id)) return;
  const auth = token;
  const controller = new AbortController();
  tracking.set(id, controller);
  updateOrderList(id, true);
  let previous;
  let finished = false;
  try {
    for (let attempt = 0; attempt < 4 && !finished && token === auth; attempt += 1) {
      try {
        const response = await fetch('/api/orders/' + encodeURIComponent(id) + '/events', {
          headers: {Authorization: 'Bearer ' + auth}, signal: controller.signal
        });
        if ([401, 403, 404].includes(response.status)) {
          updateOrderList(id, false);
          return;
        }
        if (!response.ok) throw new Error('Tracking unavailable');
        await consumeLines(response, line => {
          if (!line.startsWith('data: ')) return;
          const {status} = JSON.parse(line.slice(6));
          if (!Object.hasOwn(orderLabels, status) || previous === status) return;
          previous = status;
          addMessage(orderLabels[status] + ' · ' + id, 'order-update');
          if (terminalStatuses.has(status)) finished = true;
        });
      } catch (error) {
        if (error.name === 'AbortError') return;
      }
      if (!finished && token === auth) await new Promise(resolve => setTimeout(resolve, 2000));
    }
    if (finished) updateOrderList(id, false);
    else if (token === auth) addMessage('Live tracking paused. Ask Genie for the status of order ' + id + '.', 'trace');
  } finally {
    tracking.delete(id);
  }
}

async function loadUsual() {
  const auth = token;
  if (!auth) return;
  try {
    const response = await fetch('/api/genie/usual', {headers: {Authorization: 'Bearer ' + auth}});
    if (!response.ok) return;
    const {usual} = await response.json();
    if (token !== auth) return;
    el('usual-dish').hidden = !usual;
    if (usual) el('usual-dish').textContent = 'Your usual: ' + usual.name;
  } catch {
    // The shortcut is optional. Chat remains available.
  }
}

function setMealSuggestion() {
  const hour = Number(new Intl.DateTimeFormat('en-GB', {
    hour: '2-digit', hourCycle: 'h23', timeZone: 'Asia/Kolkata'
  }).format(new Date()));
  const meal = hour < 11 ? 'breakfast' : hour < 15 ? 'lunch' : hour < 18 ? 'a snack' : 'dinner';
  const suggestion = el('meal-suggestion');
  suggestion.dataset.prompt = 'Suggest something for ' + meal + ' within my budget.';
  suggestion.replaceChildren(el('chat-title').querySelector('svg').cloneNode(true), 'Ideas for ' + meal);
  suggestion.hidden = false;
}

const resetVoice = setupVoice(() => Boolean(token) && !busy);

function shareStatus(message) {
  el('share-status').textContent = message;
  el('share-status').hidden = !message;
}

function setInvite(invite) {
  activeInvite = invite;
  if (invite) sessionStorage.setItem('twiggyActiveInvite', JSON.stringify(invite));
  else sessionStorage.removeItem('twiggyActiveInvite');
  el('share-details').hidden = !invite;
  el('share-cart').hidden = Boolean(invite);
  clearInterval(sharedPoll);
  if (!invite) return;
  el('share-link').value = invite.url;
  sharedPoll = setInterval(async () => {
    if (Date.now() >= invite.expires_at * 1000) {
      setInvite(null);
      shareStatus('The group link expired.');
      return;
    }
    if (!busy && token) {
      await loadCart({shared: true});
    }
  }, 5000);
}

el('share-cart').addEventListener('click', async () => {
  el('share-cart').disabled = true;
  try {
    const response = await fetch('/api/group/invite', {
      method: 'POST', headers: {Authorization: 'Bearer ' + token}
    });
    if (!response.ok) throw new Error('Could not create a group link.');
    const {invite, expires_at} = await response.json();
    const url = new URL('group.html', location.href);
    url.hash = invite;
    setInvite({url: url.href, expires_at});
    shareStatus('Friends can add dishes that fit your profile and budget. You place the order.');
  } catch (error) {
    shareStatus(error.message);
  } finally {
    el('share-cart').disabled = false;
  }
});

el('copy-share').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(el('share-link').value);
    shareStatus('Group link copied.');
  } catch {
    el('share-link').select();
    shareStatus('Select and copy the link to share it.');
  }
});

el('end-share').addEventListener('click', async () => {
  el('end-share').disabled = true;
  try {
    const response = await fetch('/api/group/invite', {
      method: 'DELETE', headers: {Authorization: 'Bearer ' + token}
    });
    if (!response.ok) throw new Error('Could not close the group link. Try again.');
    setInvite(null);
    shareStatus('The group link is closed.');
  } catch (error) {
    shareStatus(error.message);
  } finally {
    el('end-share').disabled = false;
  }
});

function syncExtras() {
  el('chat-tools').hidden = !token;
  el('share-tools').hidden = !token;
  if (!token) {
    for (const controller of tracking.values()) controller.abort();
    tracking.clear();
    resetVoice();
    el('usual-dish').hidden = true;
    setInvite(null);
    return;
  }
  setMealSuggestion();
  loadUsual();
  for (const id of JSON.parse(sessionStorage.getItem('twiggyActiveOrders') || '[]')) watchOrder(id);
  const saved = JSON.parse(sessionStorage.getItem('twiggyActiveInvite'));
  setInvite(saved && saved.expires_at * 1000 > Date.now() ? saved : null);
}

el('usual-dish').addEventListener('click', () => {
  el('message').value = 'What is my usual order?';
  el('message').focus();
});
document.addEventListener('twiggy:session', syncExtras);
document.addEventListener('twiggy:location', () => {
  if (activeInvite) {
    setInvite(null);
    shareStatus('Group link closed when the delivery city changed.');
  }
  loadUsual();
});
document.addEventListener('twiggy:order', ({detail}) => {
  if (activeInvite) {
    setInvite(null);
    shareStatus('The group link closed when you placed the order.');
  }
  watchOrder(detail);
  loadUsual();
});
syncExtras();
