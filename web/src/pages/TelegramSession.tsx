import { useCallback, useEffect, useState } from 'react'
import {
  CheckCircleOutlined,
  LoginOutlined,
  SafetyCertificateOutlined,
  StopOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  Modal,
  Result,
  Space,
  Steps,
  Tag,
  Typography,
  message,
} from 'antd'
import {
  cancelTelegramSession,
  checkTelegramSession,
  getTelegramSessionStatus,
  startTelegramSession,
  submitTelegramCode,
  submitTelegramPassword,
} from '../api'
import type { TelegramSessionFlow, TelegramSessionStatus } from '../api'
import { formatUtcDateTime } from '../utils/dateTime'

const { Title, Text } = Typography

export default function TelegramSession() {
  const [status, setStatus] = useState<TelegramSessionStatus | null>(null)
  const [flow, setFlow] = useState<TelegramSessionFlow | null>(null)
  const [phone, setPhone] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [replace, setReplace] = useState(false)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState('')

  const loadStatus = useCallback(async () => {
    setLoading(true)
    try {
      const next = await getTelegramSessionStatus()
      setStatus(next)
      setFlow(next.active_flow)
      setReplace(false)
      setError('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    queueMicrotask(() => void loadStatus())
  }, [loadStatus])

  async function startLogin() {
    setSubmitting(true)
    setError('')
    try {
      const next = await startTelegramSession(phone, replace)
      setFlow(next)
      setCode('')
      setPassword('')
      message.success('验证码已发送')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  async function checkSession() {
    setChecking(true)
    setError('')
    try {
      const result = await checkTelegramSession()
      if (result.state === 'valid') message.success('Session 有效')
      else if (result.state === 'invalid') message.warning('Session 已失效')
      else if (result.state === 'error') message.error(result.detail || 'Session 检查失败')
      await loadStatus()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setChecking(false)
    }
  }

  async function submitCode() {
    if (!flow) return
    setSubmitting(true)
    setError('')
    try {
      const next = await submitTelegramCode(flow.request_id, code)
      setFlow(next)
      setCode('')
      if (next.state === 'completed') {
        message.success('Telegram 登录成功')
        await loadStatus()
      } else {
        message.info('请输入两步验证密码')
      }
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  async function submitPassword() {
    if (!flow) return
    setSubmitting(true)
    setError('')
    try {
      const next = await submitTelegramPassword(flow.request_id, password)
      setFlow(next)
      setPassword('')
      message.success('Telegram 登录成功')
      await loadStatus()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  function cancelLogin() {
    if (!flow) return
    Modal.confirm({
      title: '取消 Telegram 登录？',
      content: '已输入的手机号、验证码状态会立即清除；已有 Session 不受影响。',
      okText: '取消登录',
      okButtonProps: { danger: true },
      cancelText: '继续登录',
      onOk: async () => {
        setSubmitting(true)
        try {
          await cancelTelegramSession(flow.request_id)
          setFlow(null)
          message.info('登录已取消')
          await loadStatus()
        } catch (reason) {
          setError((reason as Error).message)
        } finally {
          setSubmitting(false)
        }
      },
    })
  }

  const currentStep =
    flow?.state === 'awaiting_code'
      ? 1
      : flow?.state === 'awaiting_password'
        ? 2
        : flow?.state === 'completed'
          ? 3
          : 0

  return (
    <div className="page-stack telegram-session-page">
      <div className="page-title-row">
        <div>
          <Title level={3}>Telegram 用户登录</Title>
          <Text type="secondary">
            在 Web 中完成验证码和两步验证，安全生成 user_session.session
          </Text>
        </div>
        <Button icon={<LoginOutlined />} onClick={() => void loadStatus()} loading={loading}>
          刷新状态
        </Button>
      </div>

      {error && <Alert type="error" showIcon closable message={error} onClose={() => setError('')} />}

      <Alert
        showIcon
        type="info"
        icon={<SafetyCertificateOutlined />}
        message="敏感信息只用于本次 Telegram 验证"
        description="验证码和两步验证密码不会写入配置、数据库、审计日志或运行日志。流程最长保留 10 分钟，取消后立即清除。"
      />

      <div className="telegram-session-grid">
        <Card className="console-card telegram-session-main" loading={loading}>
          {!status?.configured ? (
            <Result
              status="warning"
              title="Telegram API 凭据尚未配置"
              subTitle="请先在配置中心的“机器人凭据”中填写 Telegram API ID 和 API Hash，然后重启容器或服务。"
            />
          ) : flow?.state === 'completed' ? (
            <Result
              status="success"
              icon={<CheckCircleOutlined />}
              title="Telegram 登录成功"
              subTitle={`已登录 ${flow.account?.first_name || flow.phone_masked}${flow.account?.username ? ` (@${flow.account.username})` : ''}`}
              extra={<Button onClick={() => void loadStatus()}>查看 Session 状态</Button>}
            />
          ) : (
            <>
              <Steps
                className="telegram-session-steps"
                current={currentStep}
                items={[
                  { title: '输入手机号' },
                  { title: '输入验证码' },
                  { title: '两步验证' },
                  { title: '完成' },
                ]}
              />

              {!flow && (
                <Form layout="vertical" onFinish={() => void startLogin()} className="telegram-session-form">
                  <Form.Item label="Telegram 手机号" required>
                    <Input
                      value={phone}
                      onChange={(event) => setPhone(event.target.value)}
                      placeholder="+8613812345678"
                      disabled={submitting || status?.busy}
                      autoComplete="tel"
                    />
                  </Form.Item>
                  {status?.session_exists && (
                    <Form.Item>
                      <Checkbox checked={replace} onChange={(event) => setReplace(event.target.checked)}>
                        已知晓并替换现有 user_session.session
                      </Checkbox>
                    </Form.Item>
                  )}
                  {status?.busy && (
                    <Alert type="warning" showIcon message="另一个 Telegram 登录流程正在进行，请稍后刷新。" />
                  )}
                  <Button
                    type="primary"
                    htmlType="submit"
                    block
                    loading={submitting}
                    disabled={!phone.startsWith('+') || phone.length < 8 || status?.busy || (status?.session_exists && !replace)}
                  >
                    发送验证码
                  </Button>
                </Form>
              )}

              {flow?.state === 'awaiting_code' && (
                <Form layout="vertical" onFinish={() => void submitCode()} className="telegram-session-form">
                  <Alert
                    showIcon
                    type="success"
                    message={`验证码已发送至 ${flow.phone_masked}`}
                    description={`登录流程将在 ${formatUtcDateTime(flow.expires_at)} 前过期`}
                  />
                  <Form.Item label="Telegram 验证码" required>
                    <Input
                      value={code}
                      onChange={(event) => setCode(event.target.value.replace(/\s/g, ''))}
                      placeholder="请输入 Telegram 收到的验证码"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      disabled={submitting}
                    />
                  </Form.Item>
                  <Space wrap>
                    <Button type="primary" htmlType="submit" loading={submitting} disabled={!code}>
                      验证并登录
                    </Button>
                    <Button danger icon={<StopOutlined />} onClick={cancelLogin} disabled={submitting}>
                      取消登录
                    </Button>
                  </Space>
                </Form>
              )}

              {flow?.state === 'awaiting_password' && (
                <Form layout="vertical" onFinish={() => void submitPassword()} className="telegram-session-form">
                  <Alert
                    showIcon
                    type="warning"
                    message="该账号已开启两步验证"
                    description="请输入 Telegram 的两步验证密码，不是邮箱密码或验证码。"
                  />
                  <Form.Item label="两步验证密码" required>
                    <Input.Password
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                      placeholder="请输入两步验证密码"
                      autoComplete="current-password"
                      disabled={submitting}
                    />
                  </Form.Item>
                  <Space wrap>
                    <Button type="primary" htmlType="submit" loading={submitting} disabled={!password}>
                      完成登录
                    </Button>
                    <Button danger icon={<StopOutlined />} onClick={cancelLogin} disabled={submitting}>
                      取消登录
                    </Button>
                  </Space>
                </Form>
              )}
            </>
          )}
        </Card>

        <Card
          className="console-card telegram-session-status"
          title="Session 状态"
          extra={(
            <Button
              size="small"
              onClick={() => void checkSession()}
              loading={checking || status?.validation_in_progress}
              disabled={!status?.session_exists}
            >
              检查有效性
            </Button>
          )}
        >
          <div className="session-status-row">
            <Text type="secondary">当前文件</Text>
            <Tag color={status?.session_exists ? 'success' : 'default'}>
              {status?.session_exists ? '已生成' : '未生成'}
            </Tag>
          </div>
          <div className="session-status-row">
            <Text type="secondary">Telegram 验证</Text>
            <Tag
              color={
                status?.validation.state === 'valid'
                  ? 'success'
                  : status?.validation.state === 'invalid'
                    ? 'error'
                    : status?.validation.state === 'error'
                      ? 'warning'
                      : 'default'
              }
            >
              {status?.validation.state === 'valid'
                ? '有效'
                : status?.validation.state === 'invalid'
                  ? '已失效'
                  : status?.validation.state === 'error'
                    ? '检查失败'
                    : status?.validation.state === 'missing'
                      ? '未生成'
                      : '未检查'}
            </Tag>
          </div>
          {status?.session_exists && (
            <>
              <div className="session-status-row">
                <Text type="secondary">更新时间</Text>
                <Text>{formatUtcDateTime(status.session_updated_at)}</Text>
              </div>
              <div className="session-status-row">
                <Text type="secondary">文件大小</Text>
                <Text>{status.session_size != null ? `${status.session_size} B` : '-'}</Text>
              </div>
              {status.validation.checked_at && (
                <div className="session-status-row">
                  <Text type="secondary">最近检查</Text>
                  <Text>{formatUtcDateTime(status.validation.checked_at)}</Text>
                </div>
              )}
              {status.validation.account && (
                <div className="session-status-row">
                  <Text type="secondary">当前账号</Text>
                  <Text>
                    {status.validation.account.first_name}
                    {status.validation.account.username ? ` (@${status.validation.account.username})` : ''}
                  </Text>
                </div>
              )}
            </>
          )}
          {status?.validation.detail && (
            <Alert
              type={status.validation.state === 'invalid' ? 'error' : 'warning'}
              showIcon
              message={status.validation.detail}
              description={
                status.validation.state === 'invalid'
                  ? '请重新登录生成 Session；失败或取消不会覆盖旧文件。'
                  : '可能是网络或代理暂时不可用，可稍后重新检查。'
              }
            />
          )}
          <Alert
            type="warning"
            showIcon
            message="登录完成后需重启"
            description="Session 文件可立即生成，但当前运行中的用户客户端要重启容器或服务后才会加载新文件。"
          />
        </Card>
      </div>
    </div>
  )
}
