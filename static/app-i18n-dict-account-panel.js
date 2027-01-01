// Independent bilingual zh -> en dictionary for Passkey Account Panel (isolated global)
(function initAccountPanelI18nDict(global) {
  'use strict';

  const dict = Object.freeze({
    '设置 Muse': 'Set up Muse',
    '新增账号': 'Add account',
    '进入 Muse 聊天': 'Open Muse chat',
    '请重新登录账号后再试。': 'Sign in to your account again and retry.',
    '多设备账号': 'Multi-Device Account',
    'Passkey 账号与会话管理': 'Passkey account & session management',
    '关闭': 'Close',
    '正在检查登录状态...': 'Checking sign-in status...',

    '登录': 'Sign In',
    '注册': 'Register',
    '恢复': 'Recover',

    '邮箱地址': 'Email Address',
    '输入邮箱地址...': 'Enter email address...',
    '邀请码': 'Invite Code',
    '输入定向邀请码...': 'Enter invite code...',
    '恢复码': 'Recovery Code',
    '输入一次性恢复码...': 'Enter one-time recovery code...',

    '使用已绑定的 Passkey 登录账号，无需邮箱验证码。': 'Sign in with your Passkey. No email verification code is required.',
    '使用邮箱与定向邀请码注册，并在当前设备创建 Passkey。': 'Register with your email and invite code to create a Passkey on this device.',
    '恢复将创建新 Passkey，并立即使旧 Passkey、全部已有会话与旧恢复码失效。': 'Recovery creates a new Passkey and immediately invalidates your old Passkey, all active sessions, and the previous recovery code.',

    '使用 Passkey 登录': 'Sign In with Passkey',
    '正在验证 Passkey...': 'Verifying Passkey...',
    '创建 Passkey 并注册': 'Create Passkey & Register',
    '正在创建 Passkey...': 'Creating Passkey...',
    '验证恢复码并重建 Passkey': 'Recover & Replace Passkey',
    '正在恢复账号...': 'Recovering Account...',

    '保存一次性恢复码': 'Save One-Time Recovery Code',
    '注册成功！请立即保存下方恢复码。': 'Registration succeeded! Save the recovery code below now.',
    '账号已恢复，旧 Passkey 与旧会话已全部失效！请立即保存下方新恢复码。': 'Account recovered; old Passkey and sessions are revoked! Save the new recovery code below now.',
    '此恢复码仅显示这一次，离开此页后无法再次查看。': 'This recovery code is shown only once and cannot be viewed again after leaving this screen.',
    '复制恢复码': 'Copy Code',
    '已复制': 'Copied',
    '已复制恢复码到剪贴板': 'Recovery code copied to clipboard',
    '无法自动复制，请手动选择并保存恢复码': 'Unable to copy automatically. Please select and save the code manually.',
    '我已妥善保存此恢复码，知晓它不会再次显示': 'I have safely saved this recovery code and understand it will not be shown again',
    '继续进入工作台': 'Continue to Workspace',
    '恢复码已确认保存': 'Recovery code confirmed',

    '当前账号': 'Signed-In Account',
    '邮箱未验证': 'Email Unverified',
    '已开通的 Muse 可直接使用。远程操作电脑需单独授权。': 'Enabled Muse chat is available directly. Computers require separate authorization.',
    '刷新': 'Refresh',
    '刷新中...': 'Refreshing...',
    '已登录设备': 'Active Sessions',
    '暂无活跃会话': 'No active sessions',
    '当前设备': 'Current Device',
    '其他设备': 'Other Device',
    '登录时间': 'Signed in',
    '退出当前设备': 'Sign Out This Device',
    '撤销此端': 'Revoke',
    '重命名': 'Rename',
    '保存': 'Save',
    '取消': 'Cancel',
    '输入设备名称': 'Enter device name',
    '设备名称已更新': 'Device name updated',
    '撤销中...': 'Revoking...',
    '退出中...': 'Signing out...',
    '已撤销该设备会话': 'Device session revoked',
    '已退出当前设备': 'Signed out of this device',

    '请输入有效的邮箱地址': 'Please enter a valid email address',
    '请输入邀请码': 'Please enter the invite code',
    '请输入恢复码': 'Please enter the recovery code',

    '输入信息无效，请检查邮箱或填写内容': 'Invalid input. Please check your email and form fields.',
    '邀请码无效或与该邮箱不匹配': 'Invalid invite code or email mismatch.',
    '恢复码无效或已失效，请核对后重试': 'Invalid or expired recovery code. Please check and try again.',
    'Passkey 验证失败，请确认使用正确的密钥': 'Passkey verification failed. Please use the correct passkey.',
    '操作已过期，请重新发起': 'Request expired. Please try again.',
    '登录状态已失效，请重新登录': 'Session unauthorized or expired. Please sign in again.',
    '请求过于频繁，请稍后再试': 'Too many requests. Please try again later.',
    '未找到对应的账号或会话': 'Account or session was not found.',
    '账号服务暂不可用，请稍后重试': 'Account service is temporarily unavailable. Please try again later.',
    '已取消 Passkey 操作': 'Passkey prompt was cancelled.',
    '当前浏览器或设备不支持 Passkey': 'Passkey is not supported on this browser or device.',
    '操作失败，请稍后重试': 'Operation failed. Please try again.',
  });

  global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN = dict;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { dict };
  }
})(typeof window !== 'undefined' ? window : globalThis);
