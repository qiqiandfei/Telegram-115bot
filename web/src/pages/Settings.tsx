import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  DeleteOutlined,
  EyeInvisibleOutlined,
  EyeTwoTone,
  FolderAddOutlined,
  FolderOutlined,
  PlusOutlined,
  ReloadOutlined,
  SaveOutlined,
  WarningOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Collapse,
  Descriptions,
  Empty,
  Input,
  InputNumber,
  Modal,
  Segmented,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
  message,
} from 'antd'
import { getConfig, previewConfig, saveConfig, testStrategyRules } from '../api'
import type { ConfigField, ConfigPreview, ConfigSchema, StrategyTestResult } from '../api'

const { Title, Text, Paragraph } = Typography

function initialValues(schema: ConfigSchema) {
  return Object.fromEntries(
    schema.groups.flatMap((group) =>
      group.sections.flatMap((section) =>
        section.fields.map((field) => [field.path, field.value]),
      ),
    ),
  )
}

function FieldControl({
  field,
  value,
  onChange,
}: {
  field: ConfigField
  value: unknown
  onChange: (value: unknown) => void
}) {
  if (field.control === 'switch') {
    return (
      <Switch
        checked={Boolean(value)}
        onChange={onChange}
        checkedChildren="开启"
        unCheckedChildren="关闭"
      />
    )
  }
  if (field.control === 'number') {
    return (
      <InputNumber
        value={Number(value || 0)}
        min={0}
        style={{ width: '100%' }}
        onChange={(next) => onChange(next ?? 0)}
      />
    )
  }
  if (field.control === 'select' || field.control === 'strm-mode') {
    return (
      <Select
        value={String(value ?? '')}
        options={(field.options ?? []).map((option) => ({
          value: option,
          label: option,
        }))}
        onChange={onChange}
      />
    )
  }
  if (field.control === 'password') {
    return (
      <Input.Password
        value={String(value ?? '')}
        onChange={(event) => onChange(event.target.value)}
        placeholder={field.secret_configured ? '已设置，留空则保留原值' : '输入凭据'}
        iconRender={(visible) =>
          visible ? <EyeTwoTone /> : <EyeInvisibleOutlined />
        }
      />
    )
  }
  if (field.control === 'cron') {
    return (
      <div className="cron-control">
        <Input
          value={String(value ?? '')}
          onChange={(event) => onChange(event.target.value)}
          placeholder="0 20 * * *"
          className="cron-input"
        />
        <div className="cron-scale">
          <span>分</span><span>时</span><span>日</span><span>月</span><span>星期</span>
        </div>
      </div>
    )
  }
  return (
    <Input
      value={String(value ?? '')}
      prefix={field.control === 'path' ? <FolderOutlined /> : undefined}
      onChange={(event) => onChange(event.target.value)}
      placeholder={field.control === 'time' ? '例如 03:00' : field.control === 'path' ? '/完整/115/路径' : undefined}
    />
  )
}

function StrategyRuleTester({
  rules,
  sectionOptions,
}: {
  rules: Array<Record<string, unknown>>
  sectionOptions: string[]
}) {
  const [section, setSection] = useState(sectionOptions[0] || '国产原创')
  const [title, setTitle] = useState('')
  const [hasHeat, setHasHeat] = useState(false)
  const [hasReward, setHasReward] = useState(false)
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<StrategyTestResult | null>(null)
  const [testError, setTestError] = useState('')

  async function runTest() {
    if (!title.trim()) {
      setTestError('请先输入一个测试标题')
      return
    }
    setTesting(true)
    setTestError('')
    try {
      const data = await testStrategyRules({
        section_name: section,
        title: title.trim(),
        has_heat: hasHeat,
        has_reward: hasReward,
        rules,
      })
      setResult(data)
    } catch (reason) {
      setTestError((reason as Error).message)
    } finally {
      setTesting(false)
    }
  }

  return (
    <Card
      size="small"
      style={{ marginTop: 12 }}
      title="🧪 抓取策略在线测试器（实时按当前编辑中的规则验证，无需先保存）"
    >
      <Space direction="vertical" size={10} style={{ width: '100%' }}>
        <Space wrap style={{ width: '100%' }}>
          <Select
            value={section}
            style={{ width: 150 }}
            onChange={setSection}
            options={(sectionOptions.length
              ? sectionOptions
              : ['国产原创', '亚洲无码原创', '亚洲有码原创', '高清中文字幕']
            ).map((opt) => ({ value: opt, label: opt }))}
          />
          <Input
            style={{ minWidth: 320, flex: 1 }}
            placeholder="输入帖子标题，例如：【AI增强】XXX 1080P 中文字幕"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            onPressEnter={runTest}
          />
          <Space size={4}>
            <Text type="secondary">有热度</Text>
            <Switch size="small" checked={hasHeat} onChange={setHasHeat} />
          </Space>
          <Space size={4}>
            <Text type="secondary">有加分</Text>
            <Switch size="small" checked={hasReward} onChange={setHasReward} />
          </Space>
          <Button type="primary" loading={testing} onClick={runTest}>
            立即测试
          </Button>
        </Space>

        {testError && <Alert type="error" showIcon message={testError} />}

        {result && (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            <Alert
              type={result.allowed ? 'success' : 'warning'}
              showIcon
              message={result.allowed ? `允许抓取 · ${result.reason}` : `将被过滤 · ${result.reason}`}
              description={
                result.allowed && result.save_path
                  ? `最终保存目录：${result.save_path}`
                  : undefined
              }
            />
            {result.evaluations.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {result.evaluations.map((ev) => {
                  const isEffective = result.matched_rule?.index === ev.index
                  return (
                    <div
                      key={`${ev.index}-${ev.strategy_name}`}
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap',
                        alignItems: 'center',
                        gap: 8,
                        padding: '6px 10px',
                        borderRadius: 6,
                        border: '1px solid var(--ant-color-border-secondary, rgba(128,128,128,0.2))',
                      }}
                    >
                      <Tag color={isEffective ? 'success' : ev.matched ? 'cyan' : 'default'}>
                        {isEffective ? '命中（生效）' : ev.matched ? '也命中' : '未命中'}
                      </Tag>
                    <Text strong>{ev.strategy_name}</Text>
                    <Text code>{ev.pattern}</Text>
                    {ev.error ? (
                      <Tag color="error">{ev.error}</Tag>
                    ) : (
                      <Tag color={ev.pattern_matched ? 'green' : 'red'}>
                        {ev.pattern_matched ? '正则匹配' : '正则不匹配'}
                      </Tag>
                    )}
                    {ev.require_heat && (
                      <Tag color={ev.heat_ok ? 'green' : 'orange'}>
                        {ev.heat_ok ? '热度满足' : '缺少热度'}
                      </Tag>
                    )}
                      {ev.require_reward && (
                        <Tag color={ev.reward_ok ? 'green' : 'orange'}>
                          {ev.reward_ok ? '加分满足' : '缺少加分'}
                        </Tag>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </Space>
        )}
      </Space>
    </Card>
  )
}

function PathListEditor({
  field,
  value,
  onChange,
}: {
  field: ConfigField
  value: unknown
  onChange: (value: unknown) => void
}) {
  const items = Array.isArray(value) ? value.map((item) => ({ ...(item as object) })) : []
  const columns = field.columns ?? []

  function updateItem(index: number, key: string, next: unknown) {
    onChange(
      items.map((item, itemIndex) =>
        itemIndex === index ? { ...item, [key]: next } : item,
      ),
    )
  }

  return (
    <div className="path-list-editor">
      {items.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无配置项" />}
      {items.map((item, index) => (
        <div className="path-list-row" key={`${field.path}-${index}`}>
          <span className="path-list-index">{String(index + 1).padStart(2, '0')}</span>
          <div
            className={`path-list-fields ${
              field.path === 'rsshub.javbus.category'
                ? 'path-list-fields-javbus'
                : field.path === 'strategy.title_regular'
                  ? 'path-list-fields-strategy'
                  : ''
            }`}
            style={
              field.path === 'rsshub.javbus.category' ||
              field.path === 'strategy.title_regular'
                ? { gridTemplateColumns: columns.map((column) => column.width ?? '1fr').join(' ') }
                : undefined
            }
          >
            {columns.map((column) => (
              <div
                className={`path-list-field ${column.type === 'boolean-choice' ? 'path-list-field-boolean' : ''}`}
                key={column.key}
              >
                <Text type="secondary">{column.label}</Text>
                {column.type === 'select' ? (
                  <Select
                    value={String(item[column.key as keyof typeof item] ?? '')}
                    options={(column.options ?? []).map((option) => ({
                      value: option,
                      label: option,
                    }))}
                    onChange={(selected) => updateItem(index, column.key, selected)}
                  />
                ) : column.type === 'boolean-choice' ? (
                  <Select
                    className="boolean-choice-select"
                    value={Boolean(item[column.key as keyof typeof item])}
                    options={[
                      { value: false, label: '否' },
                      { value: true, label: '是' },
                    ]}
                    onChange={(selected) => updateItem(index, column.key, selected)}
                  />
                ) : column.type === 'boolean' ? (
                  <Switch
                    size="small"
                    checked={Boolean(item[column.key as keyof typeof item])}
                    onChange={(checked) => updateItem(index, column.key, checked)}
                  />
                ) : (
                  <Input
                    size="middle"
                    prefix={column.type === 'path' ? <FolderOutlined /> : undefined}
                    value={String(item[column.key as keyof typeof item] ?? '')}
                    placeholder={
                      column.type === 'path' || column.type === 'optional-path'
                        ? column.type === 'optional-path'
                          ? '留空则使用版块默认目录'
                          : '/完整/115/路径'
                        : column.type === 'regex' && field.path === 'strategy.title_regular'
                          ? '留空时全量匹配（.+）'
                        : column.label
                    }
                    onChange={(event) => updateItem(index, column.key, event.target.value)}
                  />
                )}
              </div>
            ))}
          </div>
          <Button
            className="path-list-delete"
            type="text"
            danger
            icon={<DeleteOutlined />}
            title="删除这一项"
            onClick={() => onChange(items.filter((_, itemIndex) => itemIndex !== index))}
          />
        </div>
      ))}
      <Button
        type="dashed"
        block
        icon={<PlusOutlined />}
        onClick={() =>
          onChange([
            ...items,
            Object.fromEntries(
              columns.map((column) => [
                column.key,
                ['boolean', 'readonly-boolean', 'boolean-choice'].includes(column.type ?? '')
                  ? false
                  : '',
              ]),
            ),
          ])
        }
      >
        添加配置项
      </Button>
      {field.path === 'strategy.title_regular' && (
        <StrategyRuleTester
          rules={items as Array<Record<string, unknown>>}
          sectionOptions={
            columns.find((col) => col.key === 'section_name')?.options ?? []
          }
        />
      )}
    </div>
  )
}

function CategoryEditor({
  value,
  onChange,
}: {
  value: unknown
  onChange: (value: unknown) => void
}) {
  const categories = Array.isArray(value)
    ? value.map((item) => ({
        name: String((item as Record<string, unknown>).name ?? ''),
        display_name: String((item as Record<string, unknown>).display_name ?? ''),
        media_type: String((item as Record<string, unknown>).media_type ?? 'movie'),
        path_map: Array.isArray((item as Record<string, unknown>).path_map)
          ? (item as { path_map: Array<Record<string, unknown>> }).path_map.map((mapping) => ({
              name: String(mapping.name ?? ''),
              path: String(mapping.path ?? ''),
            }))
          : [],
      }))
    : []

  function updateCategory(index: number, patch: Record<string, unknown>) {
    onChange(
      categories.map((category, categoryIndex) =>
        categoryIndex === index ? { ...category, ...patch } : category,
      ),
    )
  }

  return (
    <div className="category-editor">
      <Collapse
        defaultActiveKey={categories.map((_, index) => String(index))}
        items={categories.map((category, index) => ({
          key: String(index),
          label: (
            <div className="category-collapse-label">
              <FolderOutlined />
              <span>{category.display_name || category.name || `分类 ${index + 1}`}</span>
              <Tag>{category.path_map.length} 个目录</Tag>
            </div>
          ),
          extra: (
            <Button
              size="small"
              type="text"
              danger
              icon={<DeleteOutlined />}
              onClick={(event) => {
                event.stopPropagation()
                onChange(categories.filter((_, categoryIndex) => categoryIndex !== index))
              }}
            />
          ),
          children: (
            <div className="category-content">
              <div className="category-meta-grid single-column">
                <label>
                  <Text type="secondary">分类显示名称</Text>
                  <Input
                    value={category.display_name}
                    placeholder="例如 电影、剧集、AV"
                    onChange={(event) => updateCategory(index, { display_name: event.target.value })}
                  />
                  <Text type="secondary">内部标识由系统自动生成，无需手工维护。</Text>
                </label>
                <label>
                  <Text type="secondary">媒体类型</Text>
                  <Select
                    value={category.media_type}
                    options={[
                      { value: 'movie', label: '电影' },
                      { value: 'series', label: '剧集' },
                      { value: 'other', label: '其他（按电影流程处理）' },
                    ]}
                    onChange={(selected) => updateCategory(index, { media_type: selected })}
                  />
                  <Text type="secondary">剧集会额外询问季度，并支持单集追加。</Text>
                </label>
              </div>
              <div className="category-path-header">
                <Text strong>可选保存目录</Text>
                <Text type="secondary">用户选择该分类后会看到下面这些目录</Text>
              </div>
              {category.path_map.map((mapping, mappingIndex) => (
                <div className="category-path-row" key={`${index}-${mappingIndex}`}>
                  <Input
                    value={mapping.name}
                    placeholder="目录显示名称"
                    onChange={(event) => {
                      const next = category.path_map.map((item, itemIndex) =>
                        itemIndex === mappingIndex
                          ? { ...item, name: event.target.value }
                          : item,
                      )
                      updateCategory(index, { path_map: next })
                    }}
                  />
                  <Input
                    prefix={<FolderOutlined />}
                    value={mapping.path}
                    placeholder="/115/完整/路径"
                    onChange={(event) => {
                      const next = category.path_map.map((item, itemIndex) =>
                        itemIndex === mappingIndex
                          ? { ...item, path: event.target.value }
                          : item,
                      )
                      updateCategory(index, { path_map: next })
                    }}
                  />
                  <Button
                    type="text"
                    danger
                    icon={<DeleteOutlined />}
                    onClick={() =>
                      updateCategory(index, {
                        path_map: category.path_map.filter(
                          (_, itemIndex) => itemIndex !== mappingIndex,
                        ),
                      })
                    }
                  />
                </div>
              ))}
              <Button
                type="dashed"
                icon={<PlusOutlined />}
                onClick={() =>
                  updateCategory(index, {
                    path_map: [...category.path_map, { name: '', path: '' }],
                  })
                }
              >
                添加保存目录
              </Button>
            </div>
          ),
        }))}
      />
      <Button
        className="category-add-button"
        type="dashed"
        block
        icon={<FolderAddOutlined />}
        onClick={() =>
          onChange([
            ...categories,
            { name: '', display_name: '', media_type: 'movie', path_map: [{ name: '', path: '' }] },
          ])
        }
      >
        添加一级分类
      </Button>
    </div>
  )
}

export default function Settings() {
  const [schema, setSchema] = useState<ConfigSchema | null>(null)
  const [values, setValues] = useState<Record<string, unknown>>({})
  const [original, setOriginal] = useState<Record<string, unknown>>({})
  const [groupId, setGroupId] = useState('directories')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<ConfigPreview | null>(null)
  const [previewOpen, setPreviewOpen] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const nextSchema = await getConfig()
      const nextValues = initialValues(nextSchema)
      setSchema(nextSchema)
      setValues(nextValues)
      setOriginal(nextValues)
      setError('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    queueMicrotask(() => void load())
  }, [load])

  const changes = useMemo(
    () =>
      Object.fromEntries(
        Object.entries(values).filter(
          ([path, value]) => JSON.stringify(value) !== JSON.stringify(original[path]),
        ),
      ),
    [values, original],
  )
  const changeCount = Object.keys(changes).length
  const activeGroup = schema?.groups.find((group) => group.id === groupId) ?? schema?.groups[0]

  function fieldState(path: string) {
    const mode = values.strm_mode
    if (path === 'openlist_root') {
      return mode === 'strm_302'
        ? '当前模式使用'
        : '仅 strm_302 使用'
    }
    if (path === 'mount_root') {
      return mode === 'strm_local'
        ? '当前模式使用'
        : '仅 strm_local 使用'
    }
    if (path === 'emby_server' || path === 'api_key') {
      return mode === 'disable'
        ? 'STRM 已禁用时无需配置'
        : '当前模式可使用'
    }
    return ''
  }

  async function handlePreview() {
    if (!changeCount) {
      message.info('当前没有未保存修改')
      return
    }
    try {
      const result = await previewConfig(changes)
      setPreview(result)
      setPreviewOpen(true)
    } catch (reason) {
      message.error((reason as Error).message)
    }
  }

  async function handleSave() {
    setSaving(true)
    try {
      const result = await saveConfig(changes)
      await load()
      setPreviewOpen(false)
      message.success(
        result.restart_required
          ? '配置已保存，部分项目需要重启容器后生效'
          : '配置已保存并已更新运行时状态',
      )
    } catch (reason) {
      message.error((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="page-stack settings-page">
      <div className="page-title-row">
        <div>
          <Title level={3}>配置中心</Title>
          <Text type="secondary">按业务模块组织；每个字段都有用途说明，动态目录可直接增删</Text>
        </div>
        <Space wrap>
          <Button icon={<ReloadOutlined />} onClick={() => void load()} loading={loading}>
            重新读取
          </Button>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            disabled={!changeCount}
            onClick={handlePreview}
          >
            预览并保存 {changeCount ? `(${changeCount})` : ''}
          </Button>
        </Space>
      </div>

      {error && <Alert type="error" showIcon message={error} />}
      <Alert
        className="config-safety-alert"
        showIcon
        icon={<WarningOutlined />}
        type="info"
        message="保存采用安全写入"
        description="先预览脱敏差异，确认后自动备份为 config.yaml.bak，再通过临时文件原子替换。"
      />

      <div className="settings-navigation">
        <Segmented
          block
          value={groupId}
          onChange={(value) => setGroupId(String(value))}
          options={(schema?.groups ?? []).map((group) => ({
            value: group.id,
            label: group.title,
          }))}
        />
      </div>

      {activeGroup && (
        <>
          <div className="settings-module-header">
            <div>
              <Title level={4}>{activeGroup.title}</Title>
              <Text type="secondary">{activeGroup.description}</Text>
            </div>
            <Tag color="blue">{activeGroup.sections.length} 个配置区</Tag>
          </div>
          <div className="settings-sections">
            {activeGroup.sections.map((section) => (
              <Card className="console-card settings-section" key={section.title}>
                <div className="settings-section-header">
                  <div>
                    <Text strong>{section.title}</Text>
                    <Text type="secondary">{section.description}</Text>
                  </div>
                </div>
                {section.title === '302 / STRM 播放链路' && (
                  <div className="strm-flow">
                    <div className={values.strm_mode === 'strm_302' ? 'flow-step active' : 'flow-step'}>
                      OpenList 302
                      <span>云盘目录 → 302 播放地址</span>
                    </div>
                    <div className="flow-arrow">→</div>
                    <div className="flow-step always">
                      STRM 文件
                      <span>写入 Emby 媒体库</span>
                    </div>
                    <div className="flow-arrow">→</div>
                    <div className="flow-step always">
                      Emby 扫库
                      <span>播放时读取对应路径</span>
                    </div>
                    <div className="strm-local-note">
                      {values.strm_mode === 'strm_local'
                        ? '当前选择 strm_local：STRM 将直接写入 CD2 挂载路径。'
                        : values.strm_mode === 'disable'
                          ? '当前已禁用 STRM，不会生成文件或通知 Emby。'
                          : '当前选择 strm_302：推荐使用 OpenList 提供播放跳转。'}
                    </div>
                  </div>
                )}
                <div className="settings-section-fields">
                  {section.fields.map((field) => {
                    const isWide =
                      field.control === 'category-list' || field.control === 'path-list'
                    return (
                      <div
                        className={`settings-field-row ${isWide ? 'settings-field-row-wide' : ''}`}
                        key={field.path}
                      >
                        <div className="settings-field-copy">
                          <div className="settings-field-label">
                            <Text strong>{field.label}</Text>
                            <Space size={4}>
                              {field.sensitive && <Tag color="gold">敏感</Tag>}
                              {field.restart_required && <Tag color="blue">需重启</Tag>}
                              {fieldState(field.path) && (
                                <Tag
                                  color={
                                    fieldState(field.path).includes('当前')
                                      ? 'success'
                                      : 'default'
                                  }
                                >
                                  {fieldState(field.path)}
                                </Tag>
                              )}
                            </Space>
                          </div>
                          <Text type="secondary">{field.description}</Text>
                          <Text code className="settings-path">{field.path}</Text>
                        </div>
                        <div className="settings-field-editor">
                          {field.control === 'category-list' ? (
                            <CategoryEditor
                              value={values[field.path]}
                              onChange={(value) =>
                                setValues((current) => ({ ...current, [field.path]: value }))
                              }
                            />
                          ) : field.control === 'path-list' ? (
                            <PathListEditor
                              field={field}
                              value={values[field.path]}
                              onChange={(value) =>
                                setValues((current) => ({ ...current, [field.path]: value }))
                              }
                            />
                          ) : (
                            <FieldControl
                              field={field}
                              value={values[field.path]}
                              onChange={(value) =>
                                setValues((current) => ({ ...current, [field.path]: value }))
                              }
                            />
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </Card>
            ))}
          </div>
        </>
      )}

      <Descriptions
        size="small"
        className="config-meta"
        items={[
          { key: 'path', label: '配置文件', children: <Text code>{schema?.config_path ?? '-'}</Text> },
          { key: 'backup', label: '自动备份', children: '保存前创建 config.yaml.bak' },
          { key: 'strategy', label: '涩花策略', children: <Text code>{schema?.strategy_path ?? '-'}</Text> },
        ]}
      />

      <Modal
        open={previewOpen}
        onCancel={() => setPreviewOpen(false)}
        width={900}
        title={`确认保存 ${Object.keys(preview?.changes ?? {}).length} 项配置`}
        okText="确认保存"
        cancelText="返回修改"
        onOk={handleSave}
        confirmLoading={saving}
      >
        {preview?.restart_required && (
          <Alert
            type="warning"
            showIcon
            message="包含需要重启的项目"
            description="配置会立即写入文件，但 Telegram、115、Aria2 或 Web 连接需要重启容器后重建。"
          />
        )}
        <Alert
          type="info"
          showIcon
          message="这是脱敏预览"
          description="Token、API Key 等敏感值只显示掩码，不可复制也不会写入掩码。保存时服务端会保留原值；只有你主动输入新值时才会覆盖。"
        />
        <div className="config-diff">
          <div className="yaml-preview-header">
          <Text strong>保存结果脱敏预览</Text>
          <Text type="secondary">高亮行表示本次修改 · 不用于导出</Text>
          </div>
          <Paragraph className="config-yaml-preview">
          {(preview?.final_yaml || '没有实际差异').split('\n').map((line, index) => (
            <span
              className={preview?.changed_lines?.includes(index) ? 'yaml-line yaml-line-changed' : 'yaml-line'}
              key={`${index}-${line}`}
            >
              <span className="yaml-line-number">{index + 1}</span>
              <span className="yaml-line-content">{line || ' '}</span>
            </span>
          ))}
          </Paragraph>
          {preview?.strategy_changed && (
            <>
              <div className="yaml-preview-header strategy-preview-header">
                <Text strong>保存后的 crawling_strategy.yaml</Text>
                <Text type="secondary">涩花标题过滤与分类规则</Text>
              </div>
              <Paragraph className="config-yaml-preview">
                {(preview?.final_strategy_yaml || '').split('\n').map((line, index) => (
                  <span className="yaml-line yaml-line-changed" key={`${index}-${line}`}>
                    <span className="yaml-line-number">{index + 1}</span>
                    <span className="yaml-line-content">{line || ' '}</span>
                  </span>
                ))}
              </Paragraph>
            </>
          )}
        </div>
      </Modal>
    </div>
  )
}
