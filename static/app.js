const el = id => document.getElementById(id);
let token = sessionStorage.getItem('twiggyToken');
let signup = false;
function showAccount() {
  el('workspace').hidden = !token;
  el('signout').hidden = !token;
  el('account').hidden = Boolean(token);
}
function displayCart(cart) {
  const basket = el('basket');
  basket.replaceChildren();
  for (const item of cart.items || []) {
    const line = document.createElement('div');
    line.className = 'line';
    line.textContent = item.quantity + ' × ' + (item.name || item.dish_name || item.dish_id);
    basket.append(line);
  }
  const total = document.createElement('p');
  total.className = 'total';
  total.textContent = 'Total ₹' + (cart.total ?? 0);
  basket.append(total);
}
function bubble(value, kind) {
  const row = document.createElement('div');
  row.className = kind === 'trace' ? 'trace' : 'bubble ' + kind;
  row.textContent = value;
  el('messages').append(row);
  row.scrollIntoView({block:'nearest'});
  return row;
}
el('mode').onclick = () => {
  signup = !signup;
  el('profile').hidden = !signup;
  el('submitAuth').textContent = signup ? 'Create account' : 'Sign in';
  el('mode').textContent = signup ? 'Use existing account' : 'Create an account';
};
el('auth').onsubmit = async event => {
  event.preventDefault();
  const f = Object.fromEntries(new FormData(event.target));
  const body = {email:f.email,password:f.password};
  if (signup) body.profile = {city:f.city,address:f.address,diet:f.diet,budget:Number(f.budget),allergens:f.allergens.split(',').map(v=>v.trim()).filter(Boolean)};
  try {
    const r = await fetch('/api/' + (signup?'signup':'login'), {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data = await r.json();
    if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Check the account details.');
    token = data.token;
    sessionStorage.setItem('twiggyToken',token);
    showAccount();
    loadCart();
  } catch (e) { el('authError').textContent = e.message; }
};
el('signout').onclick = () => { sessionStorage.removeItem('twiggyToken'); location.reload(); };
el('compose').onsubmit = async event => {
  event.preventDefault();
  const input = el('message'), message = input.value.trim();
  if (!message || input.disabled) return;
  input.value = ''; input.disabled = true;
  bubble(message,'user');
  try {
    const r = await fetch('/api/genie/chat',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({message})});
    if (!r.ok) throw Error('Chat is unavailable. Check your sign-in.');
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = '', draft = null;
    while (true) {
      const {value,done} = await reader.read();
      if (done) break;
      const lines = (pending + value).split('\n');
      pending = lines.pop();
      for (const line of lines.filter(Boolean)) {
        const {type,data} = JSON.parse(line);
        if (type === 'delta') {
          if (!draft) draft = bubble('', 'genie');
          draft.append(document.createTextNode(data));
        } else if (type === 'reply' && draft) {
          draft.textContent = data;
          draft = null;
        } else if (type === 'cart') displayCart(data);
        else if (type === 'tool') { draft = null; bubble('↳ ' + data.replaceAll('_',' '),'trace'); }
        else if (type !== 'usage') bubble(data,'genie');
      }
    }
  } catch(e) { bubble(e.message,'genie'); }
  finally { input.disabled = false; input.focus(); }
};
async function loadCart() {
  if (!token) return;
  const r = await fetch('/api/genie/cart',{headers:{Authorization:'Bearer '+token}}).catch(()=>null);
  if (r?.ok) displayCart(await r.json());
}
showAccount();
loadCart();
