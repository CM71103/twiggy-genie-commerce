const el = id => document.getElementById(id);
const invite = location.hash.slice(1);
const money = new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR', maximumFractionDigits: 0});
let choices = [];
let busy = false;
let closed = false;

function renderChoices() {
  const list = el('group-dishes');
  list.replaceChildren();
  const query = el('dish-filter').value.trim().toLowerCase();
  const matches = choices.filter(dish => (dish.name + ' ' + dish.restaurant).toLowerCase().includes(query));
  el('group-empty').hidden = matches.length > 0;
  for (const dish of matches) {
    const row = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.disabled = busy;
    const name = document.createElement('strong');
    name.textContent = dish.name;
    const details = document.createElement('span');
    details.textContent = dish.restaurant + ' · ' + money.format(dish.price) + ' · ' + dish.eta + ' min';
    button.setAttribute('aria-label', 'Add ' + dish.name + ', ' + details.textContent);
    button.append(name, details);
    button.addEventListener('click', () => loadCart(dish));
    row.append(button);
    list.append(row);
  }
}

function renderCart(cart) {
  el('basket').replaceChildren();
  el('group-total').textContent = money.format(cart.total);
  for (const item of cart.items) {
    const row = document.createElement('div');
    row.className = 'cart-line';
    row.textContent = item.quantity + ' × ' + item.name;
    el('basket').append(row);
  }
  if (!cart.items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = 'The shared cart is empty.';
    el('basket').append(empty);
  }
}

async function loadCart(dish) {
  if (busy || closed || !invite) return;
  busy = true;
  let choicesChanged = false;
  if (dish) renderChoices();
  try {
    const headers = {'X-Twiggy-Invite': invite};
    if (dish) headers['Content-Type'] = 'application/json';
    const response = await fetch('/api/group/cart', {
      method: dish ? 'POST' : 'GET', headers,
      body: dish ? JSON.stringify({dish_id: dish.dish_id}) : undefined
    });
    if ([404, 422].includes(response.status)) {
      closed = true;
      el('group-workspace').hidden = true;
      throw new Error('This group link is invalid, expired, or closed.');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Shared cart unavailable.');
    choicesChanged = el('group-workspace').hidden || JSON.stringify(choices) !== JSON.stringify(data.choices);
    choices = data.choices;
    renderCart(data.cart);
    el('group-workspace').hidden = false;
    el('group-status').textContent = dish ? dish.name + ' added.' : '';
  } catch (error) {
    el('group-status').textContent = error.message;
  } finally {
    busy = false;
    if (!closed && (dish || choicesChanged)) renderChoices();
  }
}

el('dish-filter').addEventListener('input', renderChoices);
if (invite) {
  loadCart();
  setInterval(() => loadCart(), 5000);
} else {
  el('group-status').textContent = 'Open a group link from the order host.';
}
