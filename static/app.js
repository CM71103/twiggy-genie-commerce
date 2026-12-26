const el = id => document.getElementById(id);
const money = new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR', maximumFractionDigits: 2, minimumFractionDigits: 0});
const toolLabels = {
  add_to_cart: 'Updating your cart',
  preview_order: 'Preparing checkout',
  place_order: 'Placing your order',
  track_order: 'Checking order status',
  cancel_order: 'Cancelling your order'
};

let token = sessionStorage.getItem('twiggyToken');
let signup = false;
let googleOnboarding = false;
let busy = false;
let cartVersion = 0;
let cartSignature = null;
let currentProfile = null;
let supportedCities = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Pune', 'Chennai'];

function showAccount() {
  el('workspace').hidden = !token;
  el('account-nav').hidden = !token;
  el('account').hidden = Boolean(token);
  if (token) showDeliveryCity(token);
  else {
    currentProfile = null;
    el('delivery-city').hidden = true;
    el('change-location').hidden = true;
    el('location-panel').hidden = true;
  }
  document.dispatchEvent(new Event('twiggy:session'));
}

function renderLocation(profile) {
  deliveryGPS = null;
  currentProfile = profile;
  const label = profile.address ? profile.city + ' · ' + profile.address : profile.city;
  el('delivery-city').textContent = 'Delivering in ' + label;
  el('delivery-city').hidden = false;
  el('change-location').hidden = false;
  el('location-city').value = profile.city || '';
  el('location-address').value = profile.address || '';
  renderCityChips(profile.city || '');
}

function renderCityChips(activeCity) {
  const container = el('city-chips');
  if (!container) return;
  container.replaceChildren();
  const norm = activeCity.trim().toLowerCase().replace('bangalore', 'bengaluru');
  for (const city of supportedCities) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = city;
    const isCurrent = city.toLowerCase() === norm;
    btn.setAttribute('aria-pressed', isCurrent ? 'true' : 'false');
    btn.addEventListener('click', () => {
      if (city !== el('location-city').value) {
        deliveryGPS = null;
        el('location-address').value = '';
      }
      el('location-city').value = city;
      renderCityChips(city);
      el('location-status').hidden = true;
    });
    container.append(btn);
  }
}

function setLocationPanel(open) {
  el('location-panel').hidden = !open;
  el('change-location').setAttribute('aria-expanded', open ? 'true' : 'false');
  if (!open) {
    el('quick-location').dispatchEvent(new Event('cancel-detection'));
    deliveryGPS = null;
    el('location-city').value = currentProfile?.city || '';
    el('location-address').value = currentProfile?.address || '';
  }
  if (open) {
    el('location-status').hidden = true;
    el('location-city').focus();
  }
}

async function showDeliveryCity(authToken) {
  try {
    const [profileRes, citiesRes] = await Promise.all([
      fetch('/api/profile', {cache: 'no-store', headers: {Authorization: 'Bearer ' + authToken}}),
      fetch('/api/cities', {cache: 'no-store'}).catch(() => null),
    ]);
    if (citiesRes?.ok) {
      const {cities} = await citiesRes.json();
      if (Array.isArray(cities) && cities.length) supportedCities = cities;
    }
    if (!profileRes.ok || deliveryGPS) return;
    const profile = await profileRes.json();
    if (token !== authToken || !profile.city) return;
    renderLocation(profile);
  } catch {
    // Chat and checkout still work if the location label cannot load.
  }
}

async function saveLocation(payload) {
  if (!token || busy) return;
  el('quick-location').dispatchEvent(new Event('cancel-detection'));
  el('save-location').disabled = true;
  el('quick-location').disabled = true;
  for (const btn of el('city-chips').querySelectorAll('button')) btn.disabled = true;
  el('location-status').hidden = true;
  try {
    const response = await fetch('/api/profile', {
      method: 'PATCH',
      headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    if (response.status === 401 || response.status === 403) {
      expireSession();
      return;
    }
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not update location.');
    renderLocation(data.profile);
    el('checkout').hidden = true;
    el('review-cart').hidden = !Number(el('nav-count').textContent);
    if (data.city_changed) {
      el('placed').hidden = true;
      displayCart({items: [], total: 0});
      addMessage('Delivering in ' + data.profile.city + '. Ask Genie for dishes here.', 'trace');
      document.dispatchEvent(new CustomEvent('twiggy:location', {detail: data}));
    }
    const note = data.snapped_to_centre
      ? 'Nearest Twiggy city: ' + data.profile.city + '.'
      : 'Delivery location updated to ' + data.profile.city + (data.profile.address ? ' · ' + data.profile.address : '') + '.';
    el('location-status').textContent = note;
    el('location-status').hidden = false;
  } catch (error) {
    el('location-status').textContent = error.message;
    el('location-status').hidden = false;
  } finally {
    el('save-location').disabled = false;
    el('quick-location').disabled = false;
    for (const btn of el('city-chips').querySelectorAll('button')) btn.disabled = false;
  }
}

function expireSession() {
  token = null;
  currentProfile = null;
  sessionStorage.removeItem('twiggyToken');
  sessionStorage.removeItem('twiggyActiveOrders');
  sessionStorage.removeItem('twiggyActiveInvite');
  el('messages').replaceChildren();
  el('placed').hidden = true;
  el('checkout').hidden = true;
  el('location-panel').hidden = true;
  el('change-location').hidden = true;
  el('starters').hidden = false;
  el('message').value = '';
  displayCart({items: [], total: 0});
  showAccount();
  showAuthError('Your session ended. Sign in to continue.');
  el('auth').elements.email.focus();
}

function showAuthError(message) {
  el('authError').textContent = message;
  el('authError').hidden = !message;
}

function displayCart(cart) {
  cartVersion += 1;
  const basket = el('basket');
  basket.replaceChildren();
  const items = cart.items || [];
  cartSignature = JSON.stringify(items.map(item => [item.dish_id, item.quantity, item.price]));
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    const title = document.createElement('strong');
    title.textContent = 'Your cart is empty';
    const hint = document.createElement('span');
    hint.textContent = 'Choose a dish in chat to start your order.';
    empty.append(title, hint);
    basket.append(empty);
  }
  for (const item of items) {
    const line = document.createElement('div');
    line.className = 'cart-line';
    const description = document.createElement('div');
    description.textContent = item.name;
    const quantity = document.createElement('small');
    quantity.textContent = item.quantity + ' × ' + money.format(item.price);
    description.append(quantity);
    const controls = document.createElement('div');
    controls.className = 'cart-controls';
    for (const [label, change, action] of [['−', -1, 'Decrease'], ['+', 1, 'Increase'], ['Remove', 'remove', 'Remove']]) {
      if (change === -1 && item.quantity === 1) continue;
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.setAttribute('aria-label', action + ' ' + item.name);
      button.addEventListener('click', () => {
        const message = change === 'remove' ? 'Remove ' + item.name : item.name + ' × ' + (item.quantity + change);
        sendMessage(message, undefined, {cart_edit: {
          dish_id: item.dish_id, expected_quantity: item.quantity, change, price: item.price
        }});
      });
      controls.append(button);
    }
    description.append(controls);
    const subtotal = document.createElement('strong');
    subtotal.textContent = money.format(item.quantity * item.price);
    line.append(description, subtotal);
    basket.append(line);
  }
  const count = items.reduce((total, item) => total + item.quantity, 0);
  el('cart-count').textContent = count + (count === 1 ? ' item' : ' items');
  el('nav-count').textContent = count;
  el('review-cart').hidden = count === 0 || !el('checkout').hidden;
  el('cart-total').textContent = money.format(cart.total);
}

function addMessage(text, kind) {
  const row = document.createElement('div');
  row.className = kind === 'trace' ? 'trace' : 'bubble ' + kind;
  if (kind === 'error') row.setAttribute('role', 'alert');
  row.textContent = text;
  el('messages').append(row);
  scrollChat();
  return row;
}

function scrollChat() {
  const messages = el('messages');
  messages.scrollTop = messages.scrollHeight;
}

async function consumeLines(response, handleLine) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      const lines = (buffer + value).split('\n');
      buffer = lines.pop();
      for (const line of lines) if (line.trim()) handleLine(line);
    }
    if (buffer.trim()) handleLine(buffer);
  } finally {
    reader.releaseLock();
  }
}

function renderReply(row, text) {
  row.replaceChildren();
  for (const [index, part] of text.split(/\*\*([^*\n]+)\*\*/g).entries()) {
    if (index % 2) {
      const bold = document.createElement('strong');
      bold.textContent = part;
      row.append(bold);
    } else {
      row.append(document.createTextNode(part.replace(/^\s*\* +/gm, '• ')));
    }
  }
  scrollChat();
}

function displayOptions(items) {
  const list = document.createElement('ul');
  list.className = 'dish-options';
  list.setAttribute('aria-label', 'Matching dishes');
  for (const item of items) {
    const row = document.createElement('li');
    const choice = document.createElement('button');
    choice.type = 'button';
    const name = document.createElement('strong');
    name.textContent = item.name;
    const details = document.createElement('span');
    details.className = 'dish-details';
    details.textContent = item.restaurant + ' · ' + item.eta + ' min';
    const price = document.createElement('b');
    price.className = 'dish-price';
    price.textContent = money.format(item.price * item.quantity) +
      (item.quantity > 1 ? ' for ' + item.quantity : '');
    const action = document.createElement('span');
    action.className = 'dish-action';
    action.textContent = item.over_budget ? 'Review budget increase' : 'Add & review';
    choice.setAttribute('aria-label', action.textContent + ' ' + item.name + ' from ' + item.restaurant);
    choice.append(name, details, price, action);
    choice.addEventListener('click', () => {
      if (busy) return;
      for (const button of list.querySelectorAll('button')) button.disabled = true;
      sendMessage(item.over_budget ? 'Review the price for ' + item.name : 'Add ' + item.name + ' and review', item.dish_id);
    });
    row.append(choice);
    list.append(row);
  }
  el('messages').append(list);
  scrollChat();
}

el('mode').addEventListener('click', () => {
  signup = !signup;
  el('signup-location').dispatchEvent(new Event('cancel-detection'));
  el('profile').hidden = !signup;
  el('profile').disabled = !signup;
  el('auth').elements.password.autocomplete = signup ? 'new-password' : 'current-password';
  el('submitAuth').textContent = signup ? 'Create account' : 'Sign in';
  el('mode').textContent = signup ? 'Use existing account' : 'Create an account';
  showAuthError('');
});

el('auth').addEventListener('submit', async event => {
  event.preventDefault();
  const form = Object.fromEntries(new FormData(event.currentTarget));
  const body = {email: form.email, password: form.password};
  if (signup || googleOnboarding) {
    body.profile = {
      ...signupGPS, city: form.city.trim(), address: form.address.trim(), diet: form.diet,
      budget: Number(form.budget), allergens: form.allergens.split(',').map(value => value.trim()).filter(Boolean)
    };
  }
  el('submitAuth').disabled = el('mode').disabled = true;
  showAuthError('');
  try {
    const response = await fetch(googleOnboarding ? '/api/auth/google/finish' : '/api/' + (signup ? 'signup' : 'login'), {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(googleOnboarding ? body.profile : body)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check your account details.');
    startSession(data.token);
  } catch (error) {
    showAuthError(error.message);
  } finally {
    el('submitAuth').disabled = el('mode').disabled = false;
  }
});

el('signout').addEventListener('click', async () => {
  el('signout').disabled = true;
  try {
    const response = await fetch('/api/logout', {
      method: 'POST', headers: {Authorization: 'Bearer ' + token}, signal: AbortSignal.timeout(8000)
    });
    if (!response.ok && response.status !== 401) throw new Error();
  } catch {
    el('signout').disabled = false;
    addMessage('Sign-out failed. Check your connection and try again.', 'error');
    return;
  }
  sessionStorage.removeItem('twiggyToken');
  sessionStorage.removeItem('twiggyActiveOrders');
  sessionStorage.removeItem('twiggyActiveInvite');
  location.reload();
});

el('starters').addEventListener('click', event => {
  const button = event.target.closest('button[data-prompt]');
  if (!button) return;
  el('message').value = button.dataset.prompt;
  el('message').focus();
});

el('compose').addEventListener('submit', event => {
  event.preventDefault();
  sendMessage(el('message').value.trim());
});
el('approve').addEventListener('click', () => sendMessage('Yes'));
el('review-order').addEventListener('click', () => sendMessage('Preview my cart', undefined, {review_cart: true}));
el('change-location').addEventListener('click', () => setLocationPanel(el('location-panel').hidden));
el('close-location').addEventListener('click', () => setLocationPanel(false));
el('location-form').addEventListener('submit', event => {
  event.preventDefault();
  const city = el('location-city').value.trim();
  const address = el('location-address').value.trim();
  if (!city) return;
  saveLocation({city, address, ...deliveryGPS});
});
let signupGPS = null;
let deliveryGPS = null;
const signupCity = el('auth').elements.city;
signupCity.addEventListener('input', () => {
  el('signup-location').dispatchEvent(new Event('cancel-detection'));
  signupGPS = null;
  el('signup-location-status').hidden = true;
});
el('location-city').addEventListener('input', () => {
  deliveryGPS = null;
  el('location-status').hidden = true;
});
enableLocation(el('signup-location'), el('signup-location-status'), (city, coordinates) => {
  if (signupCity.value && signupCity.value !== city) el('auth').elements.address.value = '';
  signupCity.value = city;
  signupGPS = coordinates;
  return city + ' detected. Enter your street address. Creating your account saves this location for delivery estimates.';
});

function previewGPS(city, coordinates) {
  if (!token) return 'Sign in to update your location.';
  setLocationPanel(true);
  el('location-city').value = city;
  if (currentProfile?.city !== city) el('location-address').value = '';
  deliveryGPS = coordinates;
  renderCityChips(city);
  el('location-address').focus();
  return city + ' detected. Check your address and choose Update location to save your coordinates.';
}
el('quick-location').addEventListener('click', () => {
  if (el('location-panel').hidden) setLocationPanel(true);
});
enableLocation(el('quick-location'), el('location-status'), previewGPS);

async function sendMessage(message, dishId, control = {}) {
  if (!message || busy || !token) return;
  busy = true;
  el('basket').inert = true;
  const input = el('message');
  if (message === input.value.trim()) input.value = '';
  for (const button of el('messages').querySelectorAll('.dish-options button')) button.disabled = true;
  input.readOnly = true;
  el('send').disabled = true;
  el('send').setAttribute('aria-busy', 'true');
  el('starters').hidden = true;
  el('checkout').hidden = true;
  el('placed').hidden = true;
  addMessage(message, 'user');
  const pending = document.createElement('div');
  pending.className = 'reply-pending';
  pending.setAttribute('role', 'status');
  pending.setAttribute('aria-label', 'Waiting for Genie');
  pending.append(document.createElement('i'), document.createElement('i'), document.createElement('i'));
  el('messages').append(pending);
  scrollChat();

  let draft = null;
  const handleEvent = ({type, data}) => {
    if (['delta', 'reply', 'error', 'options', 'order'].includes(type)) pending.remove();
    if (type === 'delta') {
      draft ??= addMessage('', 'genie');
      draft.append(document.createTextNode(data));
      scrollChat();
    } else if (type === 'reply' && typeof data === 'string') {
      renderReply(draft ?? addMessage('', 'genie'), data);
      draft = null;
      document.dispatchEvent(new CustomEvent('twiggy:reply', {detail: data}));
    } else if (type === 'tool') {
      draft?.remove();
      draft = null;
      if (Object.hasOwn(toolLabels, data)) addMessage(toolLabels[data], 'trace');
    } else if (type === 'options') {
      displayOptions(data);
    } else if (type === 'cart') {
      displayCart(data);
    } else if (type === 'checkout') {
      el('approve').textContent = data.additional_confirmation ? 'Confirm high-value order' : 'Place order';
      el('approve').disabled = true;
      el('checkout').hidden = false;
      el('review-cart').hidden = true;
    } else if (type === 'order') {
      el('placed').textContent = 'Order placed · ' + data.order_id;
      el('placed').hidden = false;
      document.dispatchEvent(new CustomEvent('twiggy:order', {detail: data.order_id}));
    } else if (type === 'error') {
      draft?.remove();
      addMessage(data, 'error');
    }
  };

  try {
    const response = await fetch('/api/genie/chat', {
      method: 'POST', headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
      body: JSON.stringify({message, language: el('chat-language').value, select_dish: dishId, ...control})
    });
    if (response.status === 401 || response.status === 403) {
      expireSession();
      return;
    }
    if (!response.ok) throw new Error('Chat is unavailable. Please try again.');
    await consumeLines(response, line => handleEvent(JSON.parse(line)));
  } catch (error) {
    draft?.remove();
    addMessage(error.message, 'error');
  } finally {
    pending.remove();
    busy = false;
    el('basket').inert = false;
    input.readOnly = false;
    el('send').disabled = false;
    el('send').removeAttribute('aria-busy');
    el('approve').disabled = false;
    if (token) input.focus();
  }
}

async function loadCart({shared = false} = {}) {
  if (!token) return;
  const version = cartVersion;
  const authToken = token;
  try {
    const response = await fetch('/api/genie/cart', {
      cache: 'no-store', headers: {Authorization: 'Bearer ' + authToken}
    });
    if (authToken !== token || version !== cartVersion) return;
    if (response.status === 401 || response.status === 403) {
      expireSession();
      return;
    }
    if (!response.ok) throw new Error('Cart unavailable');
    const cart = await response.json();
    if (authToken === token && version === cartVersion) {
      const before = cartSignature;
      displayCart(cart);
      if (shared && before !== cartSignature && !el('checkout').hidden) {
        el('checkout').hidden = true;
        el('review-cart').hidden = !(cart.items || []).length;
        addMessage('Someone changed the shared cart. Review the updated order before placing it.', 'trace');
      }
    }
  } catch {
    if (authToken === token && version === cartVersion) {
      el('basket').firstElementChild.textContent = 'Couldn’t load your cart. Your next chat message will refresh it.';
    }
  }
}

function startSession(newToken) {
  token = newToken;
  sessionStorage.setItem('twiggyToken', token);
  el('auth').elements.password.value = '';
  showAccount();
  el('message').focus();
  loadCart();
}

async function initAccount() {
  const url = new URL(location.href);
  const result = url.searchParams.get('google');
  if (result) {
    url.searchParams.delete('google');
    history.replaceState(null, '', url);
  }
  if (result === 'continue') {
    try {
      const response = await fetch('/api/auth/google/finish', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: 'null'
      });
      if (!response.ok) throw new Error('Google sign-in expired. Please try again.');
      const data = await response.json();
      if (data.token) {
        startSession(data.token);
        return;
      }
      if (data.needs_profile) {
        googleOnboarding = true;
        el('profile').hidden = el('profile').disabled = false;
        for (const field of ['email', 'password']) {
          el(field + '-field').hidden = true;
          el('auth').elements[field].disabled = true;
        }
        el('mode').hidden = true;
        el('submitAuth').textContent = 'Save preferences';
        if (token) {
          token = null;
          sessionStorage.removeItem('twiggyToken');
        }
        showAccount();
        el('auth').elements.city.focus();
        return;
      }
    } catch (error) {
      showAuthError(error.message);
    }
  } else if (result === 'error') {
    showAuthError('Google sign-in could not finish. Please try again.');
  }
  showAccount();
  loadCart();
  try {
    const response = await fetch('/api/auth/google/available');
    if (response.ok && (await response.json()).enabled) el('google-login').hidden = false;
  } catch {
    // Email sign-in remains available.
  }
}

initAccount();
