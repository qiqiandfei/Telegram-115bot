import { useEffect, useMemo, useState } from 'react'
import {
  CheckCircleOutlined,
  ClockCircleOutlined,
  ExclamationCircleOutlined,
  FolderOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Card,
  Button,
  Col,
  Empty,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { TableProps } from 'antd'
import ReactEChartsCore from 'echarts-for-react/lib/core'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { getDashboard } from '../api'
import type { DashboardSummary, DirectorySummary } from '../api'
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
}

export default function Dashboard({ onOpenManualTasks }: Props) {
  const [days, setDays] = useState(30)
  const [bucket, setBucket] = useState<'day' | 'week' | 'month'>('day')
  const [directory, setDirectory] = useState('all')
  const [data, setData] = useState<DashboardSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    getDashboard(days, bucket)
      .then((summary) => {
        setData(summary)
        setError('')
      })
      .catch((reason: Error) => setError(reason.message))
      .finally(() => setLoading(false))
  }, [days, bucket])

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
    </div>
  )
}
