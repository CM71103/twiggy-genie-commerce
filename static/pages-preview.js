const el = id => document.getElementById(id);
el('chat-tools').hidden = false;
setupVoice(() => true);
const menu = [
  {name: 'Chilli Paneer', price: 240, minutes: 17},
  {name: 'Gentle Moong Rice', price: 160, minutes: 12}
];
const money = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', maximumFractionDigits: 0
});
let selection;
let budgetLimit = Infinity;

function message(text, sender = 'genie') {
  const row = document.createElement('div');
  row.className = 'bubble ' + sender;
  row.textContent = text;
  if (sender === 'genie') document.dispatchEvent(new CustomEvent('twiggy:reply', {detail: text}));
  el('messages').append(row);
  el('messages').scrollTop = el('messages').scrollHeight;
}

function showCart() {
  const line = document.createElement('p');
  line.className = 'empty';
  const title = document.createElement('strong');
  title.textContent = selection ? '1 × ' + selection.name : 'Your cart is empty';
  line.append(title);
  if (!selection) {
    const hint = document.createElement('span');
    hint.textContent = 'Choose a dish in chat to start your order.';
    line.append(hint);
  } else {
    line.className = 'cart-line';
    line.append(money.format(selection.price));
  }
  el('basket').replaceChildren(line);
  el('cart-count').textContent = selection ? '1 item' : '0 items';
  el('nav-count').textContent = selection ? '1' : '0';
  el('cart-total').textContent = money.format(selection?.price ?? 0);
  el('checkout').hidden = !selection;
}

function selectDish(dish) {
  if (dish.price >= budgetLimit) {
    message(dish.name + ' is above your current demo budget. Choose another dish.');
    return;
  }
  selection = dish;
  el('placed').hidden = true;
  showCart();
  message('I added ' + dish.name + ' to your demo cart.');
}

function showDishes(dishes) {
  dishes = dishes.filter(dish => dish.price < budgetLimit);
  if (!dishes.length) {
    message('The sample menu has no dishes under that amount.');
    return;
  }
  message(dishes.length === 1 ? 'Here’s one dish from the sample menu.' : 'Which dish would you like to try?');
  const choices = document.createElement('ul');
  choices.className = 'dish-options';
  choices.setAttribute('aria-label', 'Sample dishes');
  for (const dish of dishes) {
    const row = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    const name = document.createElement('strong');
    name.textContent = dish.name;
    const details = document.createElement('span');
    details.className = 'dish-details';
    details.textContent = dish.minutes + ' min';
    const price = document.createElement('b');
    price.className = 'dish-price';
    price.textContent = money.format(dish.price);
    const action = document.createElement('span');
    action.className = 'dish-action';
    action.textContent = 'Add to cart';
    button.append(name, details, price, action);
    button.addEventListener('click', () => selectDish(dish));
    row.append(button);
    choices.append(row);
  }
  el('messages').append(choices);
  el('messages').scrollTop = el('messages').scrollHeight;
}

function respond(text) {
  message(text, 'user');
  const request = text.toLowerCase();
  const budget = request.match(/(?:under|below)\s*₹?\s*(\d+)/);
  if (budget) budgetLimit = Number(budget[1]);
  if (/spicy|paneer/.test(request)) {
    showDishes([menu[0]]);
  } else if (/mild|rice/.test(request)) {
    showDishes([menu[1]]);
  } else if (/within 30|menu|options/.test(request)) {
    showDishes(menu);
  } else if (budget) {
    message('What are you in the mood for? Try something spicy or mild.');
  } else {
    message('This preview uses a small sample menu. Try “spicy vegetarian” or “under ₹300”.');
  }
}

el('account-nav').hidden = false;
el('signout').hidden = true;
el('meal-suggestion').hidden = false;
el('meal-suggestion').dataset.prompt = 'Show me the sample menu';
el('meal-suggestion').replaceChildren(el('chat-title').querySelector('svg').cloneNode(true), 'Sample menu');
el('delivery-city').textContent = 'Interactive preview · Bengaluru';
el('delivery-city').hidden = false;
el('preview-note').hidden = false;
el('approve').textContent = 'Finish demo checkout';
el('approve').addEventListener('click', () => {
  if (!selection) return;
  selection = null;
  showCart();
  el('placed').textContent = 'Demo checkout complete. No order was sent.';
  el('placed').hidden = false;
});
el('starters').addEventListener('click', event => {
  const button = event.target.closest('button[data-prompt]');
  if (button) respond(button.dataset.prompt);
});
el('compose').addEventListener('submit', event => {
  event.preventDefault();
  const text = el('message').value.trim();
  if (!text) return;
  el('message').value = '';
  respond(text);
});
showCart();

enableLocation(el('quick-location'), el('quick-location-status'), city => {
  el('delivery-city').textContent = 'Interactive preview · ' + city;
  return city + ' detected. This demo uses the same sample menu in every city.';
});
