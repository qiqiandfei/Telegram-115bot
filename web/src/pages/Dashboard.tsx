import { useEffect, useMemo, useState } from 'react'
import {
  CheckCircleOutlined,
  ClockCircleOutlined,
  CloudOutlined,
  ExclamationCircleOutlined,
  FolderOutlined,
  KeyOutlined,
  ReloadOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Card,
  Button,
  Col,
  Empty,
  Input,
  Modal,
  Progress,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import type { TableProps } from 'antd'
import ReactEChartsCore from 'echarts-for-react/lib/core'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { get115Overview, getDashboard, getLogAlerts, update115Token } from '../api'
import type { Cloud115Overview, DashboardSummary, DirectorySummary, LogAlertsResponse } from '../api'
import { formatUtcDateTime } from '../utils/dateTime'

echarts.use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const { Title, Text } = Typography

const statusMeta: Record<string, { color: string; label: string }> = {
  completed: { color: 'success', label: '已完成' },
  pending: { color: 'processing', label: '处理中' },
  manual: { color: 'warning', label: '需人工处理' },
  ignored: { color: 'default', label: '已忽略' },
  unsubmitted: { color: 'default', label: '待提交' },
}

interface Props {
  onOpenManualTasks?: () => void
  onOpenLogs?: (level?: string, keyword?: string) => void
}

export default function Dashboard({ onOpenManualTasks, onOpenLogs }: Props) {
  const [days, setDays] = useState(30)
  const [bucket, setBucket] = useState<'day' | 'week' | 'month'>('day')
  const [directory, setDirectory] = useState('all')
  const [data, setData] = useState<DashboardSummary | null>(null)
  const [alerts, setAlerts] = useState<LogAlertsResponse | null>(null)
  const [cloud115, setCloud115] = useState<Cloud115Overview | null>(null)
  const [refreshing115, setRefreshing115] = useState(false)
  const [tokenModalOpen, setTokenModalOpen] = useState(false)
  const [accessTokenInput, setAccessTokenInput] = useState('')
  const [refreshTokenInput, setRefreshTokenInput] = useState('')
  const [updatingToken, setUpdatingToken] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([
      getDashboard(days, bucket),
      getLogAlerts(24, 8).catch(() => null),
      get115Overview(false).catch(() => null),
    ])
      .then(([summary, alertData, overview115]) => {
        setData(summary)
        setAlerts(alertData)
        setCloud115(overview115)
        setError('')
      })
      .catch((reason: Error) => setError(reason.message))
      .finally(() => setLoading(false))
  }, [days, bucket])

  function handleRefresh115() {
    setRefreshing115(true)
    get115Overview(true)
      .then((res) => setCloud115(res))
      .catch(() => {})
      .finally(() => setRefreshing115(false))
  }

  async function handleSubmit115Token() {
    const access = accessTokenInput.trim()
    const refresh = refreshTokenInput.trim()
    if (!access || !refresh) {
      message.warning('请填写完整的 access_token 和 refresh_token')
      return
    }
    setUpdatingToken(true)
    try {
      const res = await update115Token(access, refresh, true)
      message.success(res.message || '115 Token 已更新并生效')
      setTokenModalOpen(false)
      setAccessTokenInput('')
      setRefreshTokenInput('')
      handleRefresh115()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '更新 Token 失败')
    } finally {
      setUpdatingToken(false)
    }
  }

  const directoryOptions = useMemo(
    () => [
      { value: 'all', label: '全部网盘目录' },
      ...(data?.directories.map((item) => ({ value: item.path, label: item.path })) ?? []),
    ],
    [data],
  )

  const timelineOption = useMemo(() => {
    if (!data) return {}
    const times = data.time_series.map((item) => item.time)
    const paths =
      directory === 'all'
        ? data.directories.map((item) => item.path)
        : data.directories.filter((item) => item.path === directory).map((item) => item.path)
    const values = new Map(
      data.directory_time_series.map((item) => [
        `${item.path}\u0000${item.time}`,
        item.total,
      ]),
    )
    const colors = ['#5b8cff', '#4fce8d', '#e6b85c', '#b37feb', '#36cfc9', '#ff7a90', '#69b1ff', '#95de64']
    return {
      tooltip: { trigger: 'axis' },
      legend: {
        type: 'scroll',
        bottom: 0,
        textStyle: { color: '#8c98aa' },
      },
      grid: { left: 48, right: 18, top: 18, bottom: 68 },
      xAxis: {
        type: 'category',
        data: times,
        axisLabel: { hideOverlap: true },
      },
      yAxis: { type: 'value', minInterval: 1 },
      series: paths.map((path, index) => ({
        name: path,
        type: 'line',
        smooth: 0.22,
        showSymbol: times.length <= 15,
        symbolSize: 6,
        connectNulls: false,
        data: times.map((time) => values.get(`${path}\u0000${time}`) ?? 0),
        itemStyle: { color: colors[index % colors.length] },
        lineStyle: { width: 2 },
        emphasis: { focus: 'series' },
      })),
    }
  }, [data, directory])

  const directoryOption = useMemo(() => {
    const paths = data?.directories.slice(0, 8).map((item) => item.path) ?? []
    const lookup = new Map(data?.directories.map((item) => [item.path, item]) ?? [])
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0 },
      grid: { left: 130, right: 24, top: 12, bottom: 42 },
      xAxis: { type: 'value', minInterval: 1 },
      yAxis: { type: 'category', inverse: true, data: paths },
      series: [
        {
          name: '已完成',
          type: 'bar',
          stack: 'status',
          data: paths.map((path) => lookup.get(path)?.completed ?? 0),
          itemStyle: { color: '#52c41a' },
        },
        {
          name: '处理中',
          type: 'bar',
          stack: 'status',
          data: paths.map((path) => lookup.get(path)?.pending ?? 0),
          itemStyle: { color: '#1677ff' },
        },
        {
          name: '需人工',
          type: 'bar',
          stack: 'status',
          data: paths.map((path) => lookup.get(path)?.manual ?? 0),
          itemStyle: { color: '#faad14' },
        },
        {
          name: '待提交',
          type: 'bar',
          stack: 'status',
          data: paths.map((path) => lookup.get(path)?.unsubmitted ?? 0),
          itemStyle: { color: '#8c98aa' },
        },
      ],
    }
  }, [data])

  const columns: TableProps<DirectorySummary>['columns'] = [
    {
      title: '网盘目录',
      dataIndex: 'path',
      key: 'path',
      ellipsis: true,
      render: (path: string) => (
        <Space>
          <FolderOutlined />
          <Text code>{path}</Text>
        </Space>
      ),
    },
    { title: '总计', dataIndex: 'total', key: 'total', sorter: (a, b) => a.total - b.total },
    { title: '已完成', dataIndex: 'completed', key: 'completed' },
    { title: '处理中', dataIndex: 'pending', key: 'pending' },
    { title: '需人工', dataIndex: 'manual', key: 'manual' },
    { title: '待提交', dataIndex: 'unsubmitted', key: 'unsubmitted' },
  ]

  if (loading && !data) {
    return (
      <div className="content-loading">
        <Spin size="large" />
      </div>
    )
  }

  return (
    <div className="page-stack">
      {error && <Alert type="error" showIcon message={error} />}
      <div className="page-title-row">
        <div>
          <Title level={3}>网盘资源概览</Title>
          <Text type="secondary">按保存目录和时间聚合，不区分资源来源类别</Text>
        </div>
        <Space wrap>
          <Select
            value={days}
            options={[
              { value: 7, label: '最近 7 天' },
              { value: 30, label: '最近 30 天' },
              { value: 90, label: '最近 90 天' },
              { value: 180, label: '最近 180 天' },
              { value: 365, label: '最近 1 年' },
              { value: 0, label: '全部时间' },
            ]}
            onChange={setDays}
            style={{ width: 130 }}
          />
          <Select
            value={bucket}
            options={[
              { value: 'day', label: '按天' },
              { value: 'week', label: '按周' },
              { value: 'month', label: '按月' },
            ]}
            onChange={setBucket}
            style={{ width: 100 }}
          />
        </Space>
      </div>

      <Row className="metric-row" gutter={[12, 12]}>
        <Col xs={12} lg={6}>
          <Card className="metric-card" style={{ '--metric-color': '#5b8cff' } as React.CSSProperties}>
            <Statistic title="资源总量" value={data?.totals.resources ?? 0} prefix={<FolderOutlined />} />
          </Card>
        </Col>
        <Col xs={12} lg={6}>
          <Card className="metric-card" style={{ '--metric-color': '#4fce8d' } as React.CSSProperties}>
            <Statistic
              title="已完成"
              value={data?.totals.completed ?? 0}
              valueStyle={{ color: '#389e0d' }}
              prefix={<CheckCircleOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} lg={6}>
          <Card className="metric-card" style={{ '--metric-color': '#5b8cff' } as React.CSSProperties}>
            <Statistic
              title="处理中"
              value={data?.totals.pending ?? 0}
              valueStyle={{ color: '#1677ff' }}
              prefix={<ClockCircleOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} lg={6}>
          <Card
            className={`metric-card ${(data?.totals.manual ?? 0) > 0 ? 'metric-card-action' : ''}`}
            style={{ '--metric-color': '#e6b85c' } as React.CSSProperties}
            hoverable={(data?.totals.manual ?? 0) > 0}
            onClick={
              (data?.totals.manual ?? 0) > 0
                ? onOpenManualTasks
                : undefined
            }
            tabIndex={(data?.totals.manual ?? 0) > 0 ? 0 : undefined}
            onKeyDown={(event) => {
              if (
                (event.key === 'Enter' || event.key === ' ') &&
                (data?.totals.manual ?? 0) > 0
              ) {
                event.preventDefault()
                onOpenManualTasks?.()
              }
            }}
          >
            <Statistic
              title="需人工处理"
              value={data?.totals.manual ?? 0}
              valueStyle={{ color: '#d48806' }}
              prefix={
                (data?.totals.manual ?? 0) > 0
                  ? <ExclamationCircleOutlined />
                  : undefined
              }
            />
            {(data?.totals.manual ?? 0) > 0 && (
              <Button
                className="metric-action-button"
                type="link"
                size="small"
                onClick={(event) => {
                  event.stopPropagation()
                  onOpenManualTasks?.()
                }}
              >
                点击处理 →
              </Button>
            )}
          </Card>
        </Col>
      </Row>

      {cloud115 && (
        <Card
          className="console-card"
          size="small"
          title={
            <Space wrap size={8}>
              <CloudOutlined />
              <span>115 网盘状态</span>
              {cloud115.user_name && <Tag color="blue">{cloud115.user_name}</Tag>}
              {cloud115.vip_level && (
                <Tag color="gold">
                  {cloud115.vip_level}
                  {cloud115.vip_expire ? ` · ${cloud115.vip_expire}` : ''}
                </Tag>
              )}
            </Space>
          }
          extra={
            <Space size={8}>
              {cloud115.fetched_at && (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  更新于 {cloud115.fetched_at.slice(11)}
                </Text>
              )}
              <Button
                type="link"
                size="small"
                icon={<KeyOutlined />}
                onClick={() => setTokenModalOpen(true)}
              >
                更新 Token
              </Button>
              <Button
                type="link"
                size="small"
                icon={<ReloadOutlined spin={refreshing115} />}
                loading={refreshing115}
                onClick={handleRefresh115}
              >
                刷新
              </Button>
            </Space>
          }
        >
          {cloud115.available ? (
            <Row gutter={[24, 12]} align="middle">
              {cloud115.quota && (
                <Col xs={24} md={cloud115.space ? 12 : 24}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                    <Text strong>本月离线配额</Text>
                    <Space size={8}>
                      <Text type="secondary">已用 {cloud115.quota.used}</Text>
                      <Text
                        strong
                        style={{
                          color:
                            cloud115.quota.percent >= 85
                              ? '#ef6b73'
                              : cloud115.quota.percent >= 70
                                ? '#e6b85c'
                                : '#4fce8d',
                        }}
                      >
                        剩余 {cloud115.quota.remaining} / {cloud115.quota.total}
                      </Text>
                    </Space>
                  </div>
                  <Progress
                    percent={cloud115.quota.percent}
                    size="small"
                    status={cloud115.quota.percent >= 90 ? 'exception' : 'active'}
                    strokeColor={
                      cloud115.quota.percent >= 85
                        ? '#ef6b73'
                        : cloud115.quota.percent >= 70
                          ? '#e6b85c'
                          : '#5b8cff'
                    }
                  />
                </Col>
              )}
              {cloud115.space && (
                <Col xs={24} md={cloud115.quota ? 12 : 24}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                    <Text strong>网盘空间</Text>
                    <Space size={8}>
                      <Text type="secondary">
                        已用 {cloud115.space.used_format} / {cloud115.space.total_format}
                      </Text>
                      <Text strong>剩余 {cloud115.space.remain_format}</Text>
                    </Space>
                  </div>
                  <Progress
                    percent={cloud115.space.percent}
                    size="small"
                    strokeColor={cloud115.space.percent >= 90 ? '#ef6b73' : '#4fce8d'}
                  />
                </Col>
              )}
            </Row>
          ) : (
            <Text type="secondary">{cloud115.error || '暂未获取到 115 账号与配额信息'}</Text>
          )}
        </Card>
      )}

      <Modal
        title="更新 115 Token"
        open={tokenModalOpen}
        onCancel={() => {
          if (!updatingToken) setTokenModalOpen(false)
        }}
        onOk={handleSubmit115Token}
        okText="验证并生效"
        cancelText="取消"
        confirmLoading={updatingToken}
        destroyOnClose
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Alert
            type="info"
            showIcon
            message="提交后会先向 115 接口验活，验证通过才热更新并写入 115_tokens.json，无需重启容器。"
          />
          <div>
            <Text strong>access_token</Text>
            <Input.TextArea
              rows={3}
              style={{ marginTop: 6 }}
              placeholder="粘贴新的 access_token"
              value={accessTokenInput}
              onChange={(e) => setAccessTokenInput(e.target.value)}
            />
          </div>
          <div>
            <Text strong>refresh_token</Text>
            <Input.TextArea
              rows={3}
              style={{ marginTop: 6 }}
              placeholder="粘贴新的 refresh_token"
              value={refreshTokenInput}
              onChange={(e) => setRefreshTokenInput(e.target.value)}
            />
          </div>
        </Space>
      </Modal>

      <Row gutter={[16, 16]}>
        <Col xs={24} xl={13}>
          <Card
            className="console-card"
            title="资源入库趋势"
            extra={
              <Select
                value={directory}
                options={directoryOptions}
                onChange={setDirectory}
                style={{ minWidth: 220 }}
              />
            }
          >
            {data?.time_series.length ? (
              <ReactEChartsCore
                echarts={echarts}
                option={timelineOption}
                notMerge
                lazyUpdate
                style={{ height: 300 }}
              />
            ) : (
              <Empty description="当前时间范围内没有资源记录" />
            )}
          </Card>
        </Col>
        <Col xs={24} xl={11}>
          <Card className="console-card" title="目录资源分布">
            {data?.directories.length ? (
              <ReactEChartsCore
                echarts={echarts}
                option={directoryOption}
                notMerge
                lazyUpdate
                style={{ height: 300 }}
              />
            ) : (
              <Empty description="暂无目录数据" />
            )}
          </Card>
        </Col>
      </Row>

      <Card
        className="console-card"
        title="目录汇总"
        extra={<Text type="secondary">共 {data?.totals.directories ?? 0} 个保存目录</Text>}
      >
        <Table
          className="data-table"
          rowKey="path"
          columns={columns}
          dataSource={data?.directories ?? []}
          pagination={{ pageSize: 10, showSizeChanger: true }}
          scroll={{ x: 720 }}
          onRow={(record) => ({
            onClick: () => setDirectory(record.path),
          })}
        />
      </Card>

      <Card className="console-card" title="最近资源">
        <Table
          className="data-table"
          rowKey={(record) => `${record.source}-${record.title}-${record.created_at}`}
          dataSource={data?.recent ?? []}
          pagination={false}
          columns={[
            { title: '资源', dataIndex: 'title', key: 'title', ellipsis: true },
            { title: '保存目录', dataIndex: 'path', key: 'path', ellipsis: true },
            {
              title: '状态',
              dataIndex: 'status',
              key: 'status',
              render: (status: string) => (
                <Tag color={statusMeta[status]?.color}>{statusMeta[status]?.label ?? status}</Tag>
              ),
            },
            {
              title: '时间',
              dataIndex: 'created_at',
              key: 'created_at',
              width: 180,
              render: formatUtcDateTime,
            },
          ]}
          scroll={{ x: 800 }}
        />
      </Card>

      <Card
        className="console-card"
        title={
          <Space wrap>
            <span>近 24 小时异常聚合</span>
            {alerts && alerts.error_count > 0 && (
              <Tag color="error">ERROR {alerts.error_count}</Tag>
            )}
            {alerts && alerts.warning_count > 0 && (
              <Tag color="warning">WARN {alerts.warning_count}</Tag>
            )}
            {alerts && alerts.total_count === 0 && (
              <Tag color="success">运行正常</Tag>
            )}
          </Space>
        }
        extra={
          <Button
            type="link"
            size="small"
            onClick={() => onOpenLogs?.('warn_error', '')}
          >
            查看全部告警日志 →
          </Button>
        }
      >
        {alerts && alerts.items.length > 0 ? (
          <Table
            className="data-table"
            size="small"
            rowKey={(record) => `${record.level}-${record.module}-${record.keyword}-${record.last_seen}`}
            dataSource={alerts.items}
            pagination={false}
            scroll={{ x: 760 }}
            columns={[
              {
                title: '级别',
                dataIndex: 'level',
                key: 'level',
                width: 96,
                render: (lvl: string) => (
                  <Tag color={lvl === 'WARNING' ? 'warning' : 'error'}>{lvl}</Tag>
                ),
              },
              {
                title: '模块',
                dataIndex: 'module',
                key: 'module',
                width: 96,
                render: (mod: string) => <Tag>{mod}</Tag>,
              },
              {
                title: '次数',
                dataIndex: 'count',
                key: 'count',
                width: 76,
                render: (count: number) => <Text strong>×{count}</Text>,
              },
              {
                title: '异常摘要',
                dataIndex: 'sample',
                key: 'sample',
                ellipsis: true,
              },
              {
                title: '最近发生',
                dataIndex: 'last_seen',
                key: 'last_seen',
                width: 168,
              },
              {
                title: '定位',
                key: 'action',
                width: 90,
                render: (_, record) => (
                  <Button
                    type="link"
                    size="small"
                    onClick={() =>
                      onOpenLogs?.(
                        record.level === 'WARNING' ? 'warning' : 'error',
                        record.keyword,
                      )
                    }
                  >
                    查日志 →
                  </Button>
                ),
              },
            ]}
          />
        ) : (
          <Text type="secondary">近 24 小时未发现 ERROR / WARNING 日志异常。</Text>
        )}
      </Card>
    </div>
  )
}
