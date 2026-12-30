const el = id => document.getElementById(id);
const mode = location.pathname;
const creating = mode === '/register';
const params = new URLSearchParams(location.search);
const nextPath = params.get('next') || '';
const next = /^\/(?:review|manage\/(?:nodes|relationships|accounts))(?:\?|$)/.test(nextPath) ? nextPath : '/account';
const suffix = next === '/account' ? '' : '?next=' + encodeURIComponent(next);
const roles = {member:'普通用户', reviewer:'审查员', admin:'管理员'};
let canDeleteAccounts = false;

function message(text, error = false) {
  el('message').textContent = text;
  el('message').classList.toggle('error', error);
}

async function request(path, data) {
  const response = await fetch(path, data === undefined ? undefined : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function form() {
  const title = creating ? '创建账号' : '登录';
  el('title').textContent = title;
  document.title = title + ' · 四大名著知识图谱';
  el('intro').textContent = creating ? '填写有效邀请码即可开通人工审查权限。' : '';
  el('submit').textContent = title;
  el('credentials').hidden = false;
  el('switch-text').textContent = creating ? '已有账号？' : '还没有账号？';
  el('switch-link').textContent = creating ? '登录' : '创建账号';
  el('switch-link').href = (creating ? '/login' : '/register') + suffix;
  el('username-hint').hidden = !creating;
  if (creating) {
    el('username').setAttribute('aria-describedby','username-hint');
    el('password').autocomplete = 'new-password';
    el('password').minLength = 10;
    el('password').setAttribute('aria-describedby','password-hint');
    el('password-hint').hidden = false;
    el('confirmation-field').hidden = false;
    el('confirmation').disabled = false;
    el('confirmation').required = true;
    el('invite-field').hidden = false;
    el('invite-code').disabled = false;
  }
  if (params.has('created') && !creating) message('账号已创建，请登录。');
}

el('credentials').addEventListener('submit', async event => {
  event.preventDefault();
  const password = el('password').value;
  if (creating && password !== el('confirmation').value) {
    el('confirmation').setAttribute('aria-invalid','true');
    el('confirmation').focus();
    message('两次输入的密码不同。', true);
    return;
  }
  el('submit').disabled = true;
  message('');
  try {
    const credentials = {username:el('username').value, password};
    if (creating) credentials.invite_code = el('invite-code').value.trim();
    await request('/api/account/' + (creating ? 'register' : 'login'), credentials);
    if (creating) location.assign('/login?created=1' + (suffix ? '&' + suffix.slice(1) : ''));
    else location.replace(next);
  } catch (error) {
    message(error.message || '暂时无法提交，请重试。', true);
  } finally {
    el('submit').disabled = false;
  }
});
el('confirmation').addEventListener('input', () => el('confirmation').removeAttribute('aria-invalid'));

el('logout').addEventListener('click', async () => {
  el('logout').disabled = true;
  try {
    await request('/api/account/logout', {});
    location.replace('/');
  } catch (error) {
    message(error.message, true);
    el('logout').disabled = false;
  }
});

async function renderUsers() {
  try {
    const {users} = await request('/api/manage/accounts?q=' + encodeURIComponent(el('search').value.trim()));
    const items = users.map(user => {
      const row = document.createElement('li');
      const details = document.createElement('div');
      const label = document.createElement('strong');
      label.textContent = user.username + ' · ' + roles[user.role];
      const count = document.createElement('small');
      count.textContent = '已审查 ' + user.reviewed + ' 条 · 通过 ' + user.approved + ' · 驳回 ' + user.rejected;
      details.append(label, count);
      row.append(details);
      if (user.role === 'admin') return row;
      const actions = document.createElement('div');
      actions.className = 'user-actions';
      const button = document.createElement('button');
      button.type = 'button';
      const enabled = user.role !== 'reviewer';
      button.textContent = enabled ? '开通审查' : '撤回权限';
      button.setAttribute('aria-label', button.textContent + ' · ' + user.username);
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          await request('/api/manage/accounts/reviewer', {username:user.username, enabled});
          await renderUsers();
          message(enabled ? '已开通审查权限。' : '已撤回审查权限。');
        } catch (error) {
          message(error.message, true);
          button.disabled = false;
        }
      });
      const deleteButton = document.createElement('button');
      deleteButton.type = 'button';
      deleteButton.className = 'delete';
      deleteButton.textContent = '删除账号';
      deleteButton.setAttribute('aria-label', '删除账号 · ' + user.username);
      deleteButton.addEventListener('click', async () => {
        if (!window.confirm('删除账号「' + user.username + '」？该账号将立即退出，已提交的审查结果会保留。')) return;
        deleteButton.disabled = button.disabled = true;
        try {
          await request('/api/manage/accounts/delete', {username:user.username});
          await renderUsers();
          message('账号已删除。');
        } catch (error) {
          message(error.message, true);
          deleteButton.disabled = button.disabled = false;
        }
      });
      actions.append(button);
      if (canDeleteAccounts) actions.append(deleteButton);
      row.append(actions);
      return row;
    });
    el('users').replaceChildren(...items);
    if (!items.length) message('未找到账号。');
  } catch (error) {
    message(error.message, true);
  }
}
el('search-form').addEventListener('submit', event => {
  event.preventDefault();
  message('');
  renderUsers();
});

if (mode === '/login' || creating) form();
else request('/api/account/me').then(({user}) => {
  const managing = mode === '/manage/accounts';
  if (!user) {
    location.replace('/login');
    return;
  }
  el('title').textContent = managing ? '账号管理' : '我的账号';
  document.title = el('title').textContent + ' · 四大名著知识图谱';
  el('intro').textContent = managing ? '查看每个账号已完成的审查，或调整审查权限。' : user.username + ' · ' + roles[user.role];
  el('profile').hidden = managing;
  el('admin').hidden = !managing;
  el('review-link').hidden = user.role === 'member';
  el('admin-link').hidden = user.role === 'member';
  el('relationships-link').hidden = user.role === 'member';
  canDeleteAccounts = user.role === 'admin';
  if (managing) renderUsers();
  else if (nextPath) message('请联系管理员开通所需权限。');
}).catch(error => message(error.message, true));
