'use strict';
const $ = id => document.getElementById(id);
const state = { user:null, conversations:[], active:null, messages:new Map(), unread:new Set(), pending:new Map(), ws:null, mode:'login', reconnect:0, timer:null, generation:0 };
const initials = name => name.trim().split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase();
const show = (id, visible) => $(id).classList.toggle('hidden', !visible);
async function api(path, options={}) {
  const response = await fetch(path, {credentials:'same-origin', ...options, headers:{'Content-Type':'application/json', ...options.headers}});
  const data = await response.json();
  if (!response.ok) { const error=new Error(data.error||'Não foi possível concluir.'); error.status=response.status; throw error; }
  return data;
}
const post = (path, data={}) => api(path,{method:'POST',body:JSON.stringify(data)});
function title(c) { return c.kind==='group' ? c.name : (c.members.find(u=>u.id!==state.user.id)?.name||'Conversa'); }
function mergeConversation(c) { const i=state.conversations.findIndex(x=>x.id===c.id); if(i<0)state.conversations.push(c);else state.conversations[i]={...state.conversations[i],...c}; }
function renderConversations() {
  const query=$('search').value.toLocaleLowerCase(); const list=$('conversations'); list.replaceChildren();
  state.conversations.sort((a,b)=>(b.last_message?.id||0)-(a.last_message?.id||0)||b.id-a.id).filter(c=>title(c).toLocaleLowerCase().includes(query)).forEach(c=>{
    const button=document.createElement('button'); button.type='button'; button.className='conversation'+(state.active===c.id?' selected':'');
    const avatar=document.createElement('span');avatar.className='avatar';avatar.textContent=c.kind==='group'?'#':initials(title(c));
    const info=document.createElement('span');info.className='conversation-info';const strong=document.createElement('strong');strong.textContent=title(c);
    const preview=document.createElement('p');preview.textContent=c.last_message?.body||(c.kind==='group'?`${c.members.length} participantes`:'Comece a conversar'); info.append(strong,preview);button.append(avatar,info);
    if(state.unread.has(c.id)){const dot=document.createElement('span');dot.className='unread';dot.textContent='•';dot.setAttribute('aria-label','Novas mensagens');button.append(dot);}
    button.onclick=()=>openConversation(c.id);list.append(button);
  }); show('empty-list',state.conversations.length===0);
}
function addMessage(message) {
  const fresh=!state.messages.has(message.id);state.messages.set(message.id,message);
  const c=state.conversations.find(c=>c.id===message.conversation_id);
  if(c&&(!c.last_message||message.id>=c.last_message.id))c.last_message=message;
  if(fresh&&state.active!==message.conversation_id&&message.sender.id!==state.user.id)state.unread.add(message.conversation_id);
  if(state.active===message.conversation_id)renderMessages();renderConversations();
}
function renderMessages() {
  const container=$('messages');const nearBottom=container.scrollHeight-container.scrollTop-container.clientHeight<120;container.replaceChildren();
  const messages=[...state.messages.values()].filter(m=>m.conversation_id===state.active).sort((a,b)=>a.id-b.id);
  if(!messages.length){const p=document.createElement('p');p.className='no-messages';p.textContent='Esta conversa está pronta. Envie a primeira mensagem.';container.append(p);}
  const c=state.conversations.find(c=>c.id===state.active);
  messages.forEach(m=>{const article=document.createElement('article');article.className='message'+(m.sender.id===state.user.id?' mine':'');
    if(c?.kind==='group'&&m.sender.id!==state.user.id){const sender=document.createElement('p');sender.className='sender';sender.textContent=m.sender.name;article.append(sender);}
    const bubble=document.createElement('div');bubble.className='bubble';bubble.textContent=m.body;const time=document.createElement('time');time.dateTime=m.created_at;time.textContent=new Date(m.created_at).toLocaleString('pt-BR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});article.append(bubble,time);container.append(article);});
  if(nearBottom)container.scrollTop=container.scrollHeight;
}
async function syncHistory(cid) {
  let after=0;for(const m of state.messages.values())if(m.conversation_id===cid)after=Math.max(after,m.id);
  while(true){const data=await api(`/api/conversations/${cid}/messages?after=${after}&limit=200`);data.items.forEach(m=>state.messages.set(m.id,m));if(!data.has_more)break;after=data.next_after;}
  if(state.active===cid)renderMessages();
}
async function refresh() {
  state.conversations=(await api('/api/conversations')).conversations;renderConversations();
  if(state.active)await syncHistory(state.active);
}
async function openConversation(cid) {
  state.active=cid;state.unread.delete(cid);const c=state.conversations.find(c=>c.id===cid);if(!c)return;
  $('chat-title').textContent=title(c);$('chat-avatar').textContent=c.kind==='group'?'#':initials(title(c));$('chat-members').textContent=c.kind==='group'?c.members.map(u=>u.name).join(', '):'Conversa privada';
  show('welcome',false);show('active-chat',true);$('workspace').classList.add('chat-open');$('chat-error').textContent='';renderConversations();renderMessages();
  try{await syncHistory(cid);$('messages').scrollTop=$('messages').scrollHeight;$('message-input').focus();}catch(e){$('chat-error').textContent=e.message;}
}
function status(connected,text){$('connection-dot').classList.toggle('online',connected);$('connection-status').textContent=text;}
function sendPending(){if(state.ws?.readyState!==WebSocket.OPEN)return;for(const item of state.pending.values())state.ws.send(JSON.stringify(item));}
function connect() {
  if(!state.user)return;const generation=state.generation;
  clearTimeout(state.timer);const ws=new WebSocket(`${location.protocol==='https:'?'wss:':'ws:'}//${location.host}/ws`);state.ws=ws;
  ws.onmessage=async event=>{if(generation!==state.generation)return;let data;try{data=JSON.parse(event.data);}catch{return;}
    if(data.type==='hello'){state.reconnect=0;status(true,'Conectado');try{await refresh();sendPending();}catch(e){$('chat-error').textContent=e.message;}}
    if(data.type==='conversation'){mergeConversation(data.conversation);renderConversations();}
    if(data.type==='message')addMessage(data.message);
    if(data.type==='ack'){state.pending.delete(data.client_id);addMessage(data.message);$('chat-error').textContent=state.pending.size?'Enviando mensagens pendentes...':'';}
    if(data.type==='error'){if(data.status&&data.status!==503)state.pending.delete(data.client_id);$('chat-error').textContent=data.error;if(data.status===401)await signOut(false);}
  };
  ws.onclose=()=>{if(generation!==state.generation||!state.user)return;status(false,'Reconectando...');const delay=Math.min(500*2**state.reconnect++,8000);state.timer=setTimeout(connect,delay);};
  ws.onerror=()=>ws.close();
}
async function enter(user){state.generation++;state.user=user;show('access',false);show('workspace',true);$('my-name').textContent=user.name;$('my-login').textContent='@'+user.username;$('my-avatar').textContent=initials(user.name);await refresh();connect();}
async function signOut(remote=true){if(remote){try{await post('/api/auth/logout');}catch(e){$('chat-error').textContent=e.message;return;}}state.generation++;state.user=null;clearTimeout(state.timer);state.ws?.close();state.messages.clear();state.pending.clear();state.conversations=[];state.active=null;state.unread.clear();$('workspace').classList.remove('chat-open');show('access',true);show('workspace',false);show('welcome',true);show('active-chat',false);$('password').value='';}
$('switch-mode').onclick=()=>{state.mode=state.mode==='login'?'register':'login';const r=state.mode==='register';document.querySelectorAll('.register-only').forEach(n=>n.classList.toggle('hidden',!r));$('name').required=r;$('access-title').textContent=r?'Crie sua conta':'Entre na conversa';$('access-subtitle').textContent=r?'Seu time já pode estar por aqui.':'Use seu login para continuar.';$('enter').textContent=r?'Criar conta':'Entrar';$('switch-question').textContent=r?'Já tem uma conta?':'Ainda não tem uma conta?';$('switch-mode').textContent=r?'Entrar':'Criar conta';$('access-error').textContent='';};
$('login-form').onsubmit=async e=>{e.preventDefault();$('enter').disabled=true;$('access-error').textContent='';try{const data={username:$('username').value,password:$('password').value,name:$('name').value};if(state.mode==='register')await post('/api/auth/register',data);await enter((await post('/api/auth/login',data)).user);}catch(error){$('access-error').textContent=error.message;}finally{$('enter').disabled=false;}};
$('logout').onclick=()=>signOut();$('search').oninput=renderConversations;$('back').onclick=()=>$('workspace').classList.remove('chat-open');
$('message-form').onsubmit=e=>{e.preventDefault();const body=$('message-input').value.trim();if(!body||!state.active)return;const client_id=globalThis.crypto?.randomUUID?crypto.randomUUID():`m-${Date.now()}-${Math.random().toString(36).slice(2)}`;state.pending.set(client_id,{type:'send',conversation_id:state.active,body,client_id});$('message-input').value='';$('chat-error').textContent=state.ws?.readyState===WebSocket.OPEN?'Enviando...':'Mensagem aguardando reconexão. Mantenha esta aba aberta.';sendPending();};
$('message-input').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('message-form').requestSubmit();}};
// Reenvio com o mesmo identificador resolve perda de ACK sem duplicar a gravação.
setInterval(()=>{if(state.pending.size)sendPending();},5000);
let allUsers=[];const selectedUsers=new Set();
function renderUsers(){const chosen=selectedUsers;const query=$('user-search').value.toLocaleLowerCase();$('user-list').replaceChildren();for(const user of allUsers.filter(u=>u.id!==state.user.id&&(u.name+' '+u.username).toLocaleLowerCase().includes(query))){const label=document.createElement('label');label.className='user-option';const input=document.createElement('input');input.type=$('conversation-kind').value==='group'?'checkbox':'radio';input.name='members';input.value=user.id;input.checked=chosen.has(String(user.id));input.onchange=()=>{if(input.type==='radio')selectedUsers.clear();if(input.checked)selectedUsers.add(String(user.id));else selectedUsers.delete(String(user.id));};const name=document.createElement('span');name.textContent=user.name;const login=document.createElement('small');login.textContent='@'+user.username;label.append(input,name,login);$('user-list').append(label);}if(!$('user-list').children.length){const p=document.createElement('p');p.textContent='Nenhuma pessoa encontrada. Peça ao seu colega para criar uma conta.';$('user-list').append(p);}}
async function newConversation(){try{selectedUsers.clear();allUsers=(await api('/api/users')).users;$('dialog-error').textContent='';$('user-search').value='';renderUsers();$('new-dialog').showModal();}catch(e){$('chat-error').textContent=e.message;}}
$('new-conversation').onclick=newConversation;$('welcome-new').onclick=newConversation;$('close-dialog').onclick=()=>$('new-dialog').close();$('user-search').oninput=renderUsers;
$('conversation-kind').onchange=()=>{selectedUsers.clear();show('group-name-label',$('conversation-kind').value==='group');renderUsers();};
$('conversation-form').onsubmit=async e=>{e.preventDefault();$('dialog-error').textContent='';try{const members=[...selectedUsers].map(Number);if(!members.length)throw new Error('Selecione pelo menos uma pessoa.');const group=$('conversation-kind').value==='group';const data=await post('/api/conversations/'+(group?'groups':'direct'),group?{name:$('group-name').value,member_ids:members}:{user_id:members[0]});mergeConversation(data.conversation);$('new-dialog').close();await openConversation(data.conversation.id);}catch(error){$('dialog-error').textContent=error.message;}};
api('/api/auth/me').then(data=>enter(data.user)).catch(()=>{});
