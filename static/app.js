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
let busy = false;
let cartVersion = 0;

function showAccount() {
  el('workspace').hidden = !token;
  el('account-nav').hidden = !token;
  el('account').hidden = Boolean(token);
  if (token && !el('messages').hasChildNodes()) {
    addMessage('What sounds good? Tell me a dish you like or a cuisine you’re in the mood for.', 'genie');
  }
  if (token) showDeliveryCity(token);
  else el('delivery-city').hidden = true;
}

async function showDeliveryCity(authToken) {
  try {
    const response = await fetch('/api/profile', {
      cache: 'no-store', headers: {Authorization: 'Bearer ' + authToken}
    });
    if (!response.ok) return;
    const {city} = await response.json();
    if (token !== authToken || !city) return;
    el('delivery-city').textContent = 'Delivering in ' + city;
    el('delivery-city').hidden = false;
  } catch {
    // Chat and checkout still work if the location label cannot load.
  }
}

function expireSession() {
  token = null;
  sessionStorage.removeItem('twiggyToken');
  el('messages').replaceChildren();
  el('placed').hidden = true;
  el('checkout').hidden = true;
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
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = 'Dishes you choose will appear here.';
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
    const subtotal = document.createElement('strong');
    subtotal.textContent = money.format(item.quantity * item.price);
    line.append(description, subtotal);
    basket.append(line);
  }
  const count = items.reduce((total, item) => total + item.quantity, 0);
  el('cart-count').textContent = count + (count === 1 ? ' item' : ' items');
  el('nav-count').textContent = count;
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
    details.textContent = money.format(item.price) + ' · ' + item.eta + ' min';
    choice.append(name, details);
    choice.addEventListener('click', () => {
      if (busy) return;
      el('message').value = 'Add one ' + item.name + ' to my cart.';
      el('message').focus();
    });
    row.append(choice);
    list.append(row);
  }
  el('messages').append(list);
  scrollChat();
}

el('mode').addEventListener('click', () => {
  signup = !signup;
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
  if (signup) {
    body.profile = {
      city: form.city.trim(), address: form.address.trim(), diet: form.diet,
      budget: Number(form.budget), allergens: form.allergens.split(',').map(value => value.trim()).filter(Boolean)
    };
  }
  el('submitAuth').disabled = el('mode').disabled = true;
  showAuthError('');
  try {
    const response = await fetch('/api/' + (signup ? 'signup' : 'login'), {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check your account details.');
    token = data.token;
    sessionStorage.setItem('twiggyToken', token);
    el('auth').elements.password.value = '';
    showAccount();
    el('message').focus();
    loadCart();
  } catch (error) {
    showAuthError(error.message);
  } finally {
    el('submitAuth').disabled = el('mode').disabled = false;
  }
});

el('signout').addEventListener('click', () => {
  sessionStorage.removeItem('twiggyToken');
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

async function sendMessage(message) {
  if (!message || busy || !token) return;
  busy = true;
  const input = el('message');
  if (message === input.value.trim()) input.value = '';
  input.readOnly = true;
  el('send').disabled = true;
  el('send').textContent = 'Sending…';
  el('starters').hidden = true;
  el('checkout').hidden = true;
  el('placed').hidden = true;
  addMessage(message, 'user');

  let draft = null;
  const handleEvent = ({type, data}) => {
    if (type === 'delta') {
      draft ??= addMessage('', 'genie');
      draft.append(document.createTextNode(data));
      scrollChat();
    } else if (type === 'reply' && typeof data === 'string') {
      renderReply(draft ?? addMessage('', 'genie'), data);
      draft = null;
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
    } else if (type === 'order') {
      el('placed').textContent = 'Order placed · ' + data.order_id;
      el('placed').hidden = false;
    } else if (type === 'error') {
      draft?.remove();
      addMessage(data, 'error');
    }
  };

  try {
    const response = await fetch('/api/genie/chat', {
      method: 'POST', headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
      body: JSON.stringify({message})
    });
    if (response.status === 401 || response.status === 403) {
      expireSession();
      return;
    }
    if (!response.ok) throw new Error('Chat is unavailable. Please try again.');
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      const lines = (buffer + value).split('\n');
      buffer = lines.pop();
      for (const line of lines) if (line.trim()) handleEvent(JSON.parse(line));
    }
    if (buffer.trim()) handleEvent(JSON.parse(buffer));
  } catch (error) {
    draft?.remove();
    addMessage(error.message, 'error');
  } finally {
    busy = false;
    input.readOnly = false;
    el('send').disabled = false;
    el('send').textContent = 'Send';
    el('approve').disabled = false;
    if (token) input.focus();
  }
}

async function loadCart() {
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
    if (authToken === token && version === cartVersion) displayCart(cart);
  } catch {
    if (authToken === token && version === cartVersion) {
      el('basket').firstElementChild.textContent = 'Couldn’t load your cart. Your next chat message will refresh it.';
    }
  }
}

showAccount();
loadCart();
