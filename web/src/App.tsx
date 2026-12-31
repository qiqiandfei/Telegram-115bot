import { lazy, Suspense, useEffect, useState } from 'react'
import {
  DashboardOutlined,
  FileSearchOutlined,
  LogoutOutlined,
  ReloadOutlined,
  ScheduleOutlined,
  UnorderedListOutlined,
  SettingOutlined,
  AuditOutlined,
  LoginOutlined,
  DatabaseOutlined,
  CloudSyncOutlined,
  VideoCameraOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  ConfigProvider,
  Divider,
  Layout,
  Menu,
  Spin,
  Tooltip,
  Typography,
  message,
  theme,
} from 'antd'
import type { MenuProps } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { BulbOutlined, BulbFilled } from '@ant-design/icons'
import { getSession, logout } from './api'
import Login from './pages/Login'
import './App.css'

const { Header, Sider, Content } = Layout
const { Text } = Typography

type PageKey = 'dashboard' | 'tasks' | 'media-vault' | 'sehua-vault' | 'strm-sync' | 'subscriptions' | 'logs' | 'settings' | 'telegram-session' | 'audit'
type ThemeMode = 'light' | 'dark'

const Dashboard = lazy(() => import('./pages/Dashboard'))
const Tasks = lazy(() => import('./pages/Tasks'))
const Subscriptions = lazy(() => import('./pages/Subscriptions'))
const Logs = lazy(() => import('./pages/Logs'))
const Settings = lazy(() => import('./pages/Settings'))
const Audit = lazy(() => import('./pages/Audit'))
const TelegramSession = lazy(() => import('./pages/TelegramSession'))
const MediaVault = lazy(() => import('./pages/MediaVault'))
const SehuaVault = lazy(() => import('./pages/SehuaVault'))
const StrmSync = lazy(() => import('./pages/StrmSync'))

const menuItems: MenuProps['items'] = [
  { key: 'dashboard', icon: <DashboardOutlined />, label: '资源概览' },
  { key: 'tasks', icon: <UnorderedListOutlined />, label: '任务中心' },
  { key: 'media-vault', icon: <VideoCameraOutlined />, label: '光影典藏' },
  { key: 'sehua-vault', icon: <DatabaseOutlined />, label: '花堂影志' },
  { key: 'strm-sync', icon: <CloudSyncOutlined />, label: 'STRM 同步' },
  {
    type: 'divider',
  },
  { key: 'subscriptions', icon: <ScheduleOutlined />, label: '订阅管理' },
  { key: 'settings', icon: <SettingOutlined />, label: '配置中心' },
  { key: 'telegram-session', icon: <LoginOutlined />, label: 'Telegram 登录' },
  { key: 'audit', icon: <AuditOutlined />, label: '操作审计' },
  { key: 'logs', icon: <FileSearchOutlined />, label: '运行日志' },
]

const pageLabels: Record<PageKey, string> = {
  dashboard: '资源概览',
  tasks: '任务中心',
  'media-vault': '光影典藏',
  'sehua-vault': '花堂影志',
  'strm-sync': 'STRM 同步',
  subscriptions: '订阅状态',
  logs: '运行日志',
  settings: '配置中心',
  'telegram-session': 'Telegram 用户登录',
  audit: '操作审计',
}

function App() {
  const [authenticated, setAuthenticated] = useState(false)
  const [checkingSession, setCheckingSession] = useState(true)
  const [username, setUsername] = useState('')
  const [version, setVersion] = useState('v3.5.0')
  const [page, setPage] = useState<PageKey>('dashboard')
  const [refreshKey, setRefreshKey] = useState(0)
  const [taskStatus, setTaskStatus] = useState<
    'all' | 'pending' | 'manual' | 'ignored' | 'archived'
  >('manual')
  const [logFilter, setLogFilter] = useState<{
    level: string
    keyword: string
    nonce: number
  }>({ level: 'all', keyword: '', nonce: 0 })
  const [error, setError] = useState('')
  const [themeMode, setThemeMode] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem('115bot-theme')
    if (saved === 'light' || saved === 'dark') return saved
    return 'dark'
  })

  useEffect(() => {
    localStorage.setItem('115bot-theme', themeMode)
    document.documentElement.dataset.theme = themeMode
  }, [themeMode])

  useEffect(() => {
    getSession()
      .then((session) => {
        setAuthenticated(session.authenticated)
        setUsername(session.username ?? '')
        setVersion(session.version ?? 'v3.5.0')
      })
      .catch((reason: Error) => setError(reason.message))
      .finally(() => setCheckingSession(false))
  }, [])

  async function handleLogout() {
    try {
      await logout()
      setAuthenticated(false)
      setUsername('')
      setPage('dashboard')
    } catch (reason) {
      message.error((reason as Error).message)
    }
  }

  function handleLogin(name: string) {
    setAuthenticated(true)
    setUsername(name)
    setError('')
  }

  let content
  if (page === 'tasks') content = <Tasks key={`${refreshKey}-${taskStatus}`} initialStatus={taskStatus} />
  else if (page === 'media-vault') content = <MediaVault key={refreshKey} />
  else if (page === 'sehua-vault') content = <SehuaVault key={refreshKey} />
  else if (page === 'strm-sync') content = <StrmSync key={refreshKey} />
  else if (page === 'subscriptions') content = <Subscriptions key={refreshKey} />
  else if (page === 'logs') content = (
    <Logs
      key={`${refreshKey}-${logFilter.nonce}`}
      initialLevel={logFilter.level}
      initialKeyword={logFilter.keyword}
    />
  )
  else if (page === 'settings') content = <Settings key={refreshKey} />
  else if (page === 'telegram-session') content = <TelegramSession key={refreshKey} />
  else if (page === 'audit') content = <Audit key={refreshKey} />
  else content = (
    <Dashboard
      key={refreshKey}
      onOpenManualTasks={() => {
        setTaskStatus('manual')
        setPage('tasks')
      }}
      onOpenLogs={(level = 'warn_error', keyword = '') => {
        setLogFilter((prev) => ({ level, keyword, nonce: prev.nonce + 1 }))
        setPage('logs')
      }}
    />
  )

  return (
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm:
          themeMode === 'dark'
            ? theme.darkAlgorithm
            : theme.defaultAlgorithm,
        token: {
          colorPrimary: themeMode === 'dark' ? '#5b8cff' : '#4f7cff',
          colorSuccess: '#4fce8d',
          colorWarning: '#e6b85c',
          colorError: '#ef6b73',
          borderRadius: 7,
          borderRadiusLG: 9,
          fontSize: 13,
          colorBgLayout: themeMode === 'dark' ? '#090c12' : '#eef1f4',
          colorBgContainer: themeMode === 'dark' ? '#0f131b' : '#f8fafb',
          colorBgElevated: themeMode === 'dark' ? '#131822' : '#fbfcfd',
          colorBorder: themeMode === 'dark' ? '#242b38' : '#d8dee6',
          colorBorderSecondary: themeMode === 'dark' ? '#1c222d' : '#e3e7ec',
          colorText: themeMode === 'dark' ? '#e7ebf2' : '#344054',
          colorTextSecondary: themeMode === 'dark' ? '#8893a5' : '#738094',
          boxShadow: themeMode === 'dark'
            ? '0 18px 50px rgba(0, 0, 0, 0.22)'
            : '0 14px 38px rgba(25, 42, 70, 0.08)',
        },
        components: {
          Layout: {
            siderBg: themeMode === 'dark' ? '#0c1017' : '#ffffff',
            headerBg: themeMode === 'dark' ? '#0c1017' : '#ffffff',
            bodyBg: themeMode === 'dark' ? '#090c12' : '#eef1f4',
          },
          Menu: {
            darkItemBg: '#0c1017',
            darkItemSelectedBg: '#182130',
            darkItemSelectedColor: '#8cb1ff',
            darkItemHoverBg: '#121823',
          },
          Card: {
            paddingLG: 18,
          },
          Table: {
            headerBg: themeMode === 'dark' ? '#11161f' : '#f0f3f6',
            rowHoverBg: themeMode === 'dark' ? '#141b26' : '#f1f4f7',
            borderColor: themeMode === 'dark' ? '#202734' : '#dfe5eb',
          },
          Button: {
            controlHeight: 34,
          },
        },
      }}
    >
      {checkingSession ? (
        <div className="page-loading">
          <Spin size="large" tip="正在连接控制台" />
        </div>
      ) : !authenticated ? (
        <Login
          onLogin={handleLogin}
          initialError={error}
          themeMode={themeMode}
          onToggleTheme={() => setThemeMode((mode) => mode === 'dark' ? 'light' : 'dark')}
        />
      ) : (
        <Layout className="app-layout">
          <Sider
            breakpoint="lg"
            collapsedWidth="0"
            className="app-sider"
            width={224}
          >
            <div className="brand">
              <img className="brand-icon brand-image" src="/api/brand.png" alt="115Bot" />
              <div>
                <strong>115Bot</strong>
              </div>
            </div>
            <div className="sidebar-label">工作区</div>
            <Menu
              theme="dark"
              mode="inline"
              selectedKeys={[page]}
              items={menuItems}
              onClick={({ key }) => setPage(key as PageKey)}
            />
            <div className="sidebar-bottom">
              <div className="runtime-card">
                <span className="status-dot" />
                <div>
                  <strong>系统运行中</strong>
                  <span>本地数据库已连接</span>
                </div>
              </div>
              <Divider />
              <div className="sidebar-user">
                <div className="admin-avatar" aria-label={`${username} 头像`}>
                  {username.slice(0, 1).toUpperCase() || 'A'}
                </div>
                <div>
                  <strong>{username}</strong>
                  <span className="sidebar-version">{version}</span>
                </div>
              </div>
            </div>
          </Sider>
          <Layout>
            <Header className="app-header">
              <div className="header-title">
                <Text strong>{pageLabels[page]}</Text>
              </div>
              <div className="header-actions">
                <Tooltip title={themeMode === 'dark' ? '切换亮色主题' : '切换暗色主题'}>
                  <Button
                    className="header-icon-button"
                    icon={themeMode === 'dark' ? <BulbOutlined /> : <BulbFilled />}
                    onClick={() => setThemeMode((mode) => mode === 'dark' ? 'light' : 'dark')}
                  />
                </Tooltip>
                <Tooltip title="刷新数据">
                  <Button
                    className="header-icon-button"
                    icon={<ReloadOutlined />}
                    onClick={() => setRefreshKey((key) => key + 1)}
                  />
                </Tooltip>
                <Tooltip title="退出登录">
                  <Button className="header-icon-button" icon={<LogoutOutlined />} onClick={handleLogout} />
                </Tooltip>
              </div>
            </Header>
            <Content className="app-content">
              {error && (
                <Alert
                  className="page-alert"
                  type="error"
                  showIcon
                  closable
                  message={error}
                  onClose={() => setError('')}
                />
              )}
              <Suspense fallback={<div className="content-loading"><Spin size="large" /></div>}>
                {content}
              </Suspense>
            </Content>
          </Layout>
        </Layout>
      )}
    </ConfigProvider>
  )
}

export default App
