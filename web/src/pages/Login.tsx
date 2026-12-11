import {
  BulbFilled,
  BulbOutlined,
  LockOutlined,
  SafetyCertificateOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { Alert, Button, Card, Form, Input, Typography } from 'antd'
import { useState } from 'react'
import { login } from '../api'

const { Title, Text } = Typography

interface Props {
  initialError: string
  onLogin: (username: string) => void
  themeMode: 'light' | 'dark'
  onToggleTheme: () => void
}

export default function Login({ initialError, onLogin, themeMode, onToggleTheme }: Props) {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(initialError)

  async function handleSubmit(values: { username: string; password: string }) {
    setLoading(true)
    setError('')
    try {
      const session = await login(values.username, values.password)
      onLogin(session.username ?? values.username)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="login-page">
      <div className="login-panel">
        <div className="login-brand">
          <img src="/api/brand.png" alt="Telegram-115Bot" />
          <div>
            <strong>Telegram-115Bot</strong>
            <span>Web 控制台</span>
          </div>
        </div>
        <Card className="login-card" bordered={false}>
        <Button
          className="login-theme-button"
          shape="circle"
          icon={themeMode === 'dark' ? <BulbOutlined /> : <BulbFilled />}
          title={themeMode === 'dark' ? '切换亮色主题' : '切换暗色主题'}
          onClick={onToggleTheme}
        />
        <Title level={3} className="login-title">登录控制台</Title>
        <Text type="secondary">输入本地管理员账号继续</Text>
        {error && <Alert className="login-alert" type="error" showIcon message={error} />}
        <Form layout="vertical" onFinish={handleSubmit} className="login-form">
          <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
            <Input
              size="large"
              prefix={<UserOutlined />}
              placeholder="用户名"
              autoComplete="username"
            />
          </Form.Item>
          <Form.Item name="password" rules={[{ required: true, message: '请输入密码' }]}>
            <Input.Password
              size="large"
              prefix={<LockOutlined />}
              placeholder="密码"
              autoComplete="current-password"
            />
          </Form.Item>
          <Button
            className="login-submit"
            block
            size="large"
            type="primary"
            htmlType="submit"
            loading={loading}
          >
            进入控制台
          </Button>
        </Form>
        <Text type="secondary" className="login-note">
          本地管理服务 · 凭据仅发送到当前服务器
        </Text>
        <div className="login-security-note">
          <SafetyCertificateOutlined />
          <span>仅建议通过局域网或受保护的 HTTPS 入口访问</span>
        </div>
        </Card>
      </div>
    </div>
  )
}
