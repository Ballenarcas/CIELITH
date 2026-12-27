import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import {
  aiSettings,
  budget,
  fakeApi,
  invalid,
  serverError,
  unverifiedModel,
  verifiedModel,
  withoutKey,
} from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

import { fetchAiSettings, formatEur, type AiModel } from './api'

afterEach(() => setCsrfToken(null))

describe('AI settings', () => {
  it('shows the active provider, model, limits and current spending', async () => {
    fakeApi({
      budget: budget({
        spent_eur: 5.5,
        estimated_eur: 0.25,
        remaining_eur: 4.5,
        percent: 55,
        reached: [50],
        requests: 12,
        by_model: [
          {
            provider: 'anthropic',
            model: 'claude-opus-5-5',
            requests: 12,
            input_tokens: 120000,
            output_tokens: 40000,
            cost_eur: 5.5,
          },
        ],
      }),
    })
    renderApp('/settings')

    const providers = await screen.findByRole('radiogroup', { name: 'AI provider' })
    expect(within(providers).getByRole('radio', { name: /OpenAI/ })).toBeChecked()
    expect(within(providers).getByRole('radio', { name: /Anthropic/ })).not.toBeChecked()
    expect(within(providers).getAllByText('API key configured')).toHaveLength(1)
    expect(screen.getByLabelText('Model')).toHaveValue('gpt-6-luna')
    expect(screen.getByLabelText('Monthly budget (EUR)')).toHaveValue(10)
    expect(screen.getByLabelText('Maximum output tokens per reply')).toHaveValue(4096)
    expect(screen.getByRole('checkbox', { name: /Block new requests/ })).toBeChecked()

    // Once in the summary and once in the per-model table.
    expect(await screen.findAllByText(/€5\.50/)).toHaveLength(2)
    expect(screen.getByText(/€4\.50 estimated remaining · 55\.0% used/)).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Monthly AI budget used' })).toHaveAttribute(
      'aria-valuenow',
      '55',
    )
    expect(
      screen.getByText('Warning: 50% of the monthly budget has been used.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/€0\.25 of this is based on estimated token counts/),
    ).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'Usage by model this month' })
    expect(within(table).getByRole('rowheader', { name: 'claude-opus-5-5' })).toBeInTheDocument()
    expect(screen.getByText(/not a guaranteed cap/)).toBeInTheDocument()

    // The shipped catalog rate is undated: one effective rate, explained as an estimate.
    expect(screen.getByText(/Converted at 1\.05 EUR per USD/)).toHaveTextContent(
      'parity fallback: no verified reference rate configured',
    )
    expect(screen.getByText(/5% safety margin/)).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent(
      'The exchange rate has no date, so it is treated as an estimate',
    )
    expect(screen.getByText(/Amounts use an estimated exchange rate/)).toBeInTheDocument()

    // FX-9, checked on concrete elements rather than by scanning the page for words.
    // 1. The month's amount sits under the estimate label, and the remaining amount says so too.
    expect(screen.getByText(/^Estimated spend,/).parentElement).toHaveTextContent('€5.50')
    expect(screen.getByText(/€4\.50 estimated remaining/)).toBeInTheDocument()
    expect(screen.queryByText(/€4\.50 remaining/)).not.toBeInTheDocument()
    // 2. The required negative clarifications are shown: not an invoice, not a guaranteed cap.
    expect(screen.getByText(/not your provider's invoice/)).toHaveTextContent(
      'not a guaranteed cap',
    )
    // 3. The per-model amounts are labelled as an estimate, and only as an estimate.
    const headers = within(table).getAllByRole('columnheader')
    const costColumn = headers.findIndex((h) => h.textContent === 'Estimated cost')
    expect(costColumn).toBeGreaterThan(-1)
    expect(within(table).queryByRole('columnheader', { name: 'Cost' })).not.toBeInTheDocument()
    // 4. Each per-model amount is in that column, not under a final-cost heading.
    const [, row] = within(table).getAllByRole('row')
    expect(row?.children[costColumn]).toHaveTextContent('€5.50')
  })

  it('shows a dated rate without any estimate warning', async () => {
    fakeApi({
      aiSettings: aiSettings({
        usd_to_eur: 0.966,
        fx: {
          source: 'environment',
          reference: 'environment variable AI_USD_TO_EUR',
          as_of: '2026-11-01',
          estimated: false,
          stale: false,
          margin: 0.05,
          max_age_days: 30,
        },
      }),
      budget: budget({ fx_estimated: false }),
    })
    renderApp('/settings')

    const rate = await screen.findByText(/Converted at 0\.966 EUR per USD/)
    expect(rate).toHaveTextContent('environment variable AI_USD_TO_EUR, dated 2026-11-01')
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    await screen.findByText(/remaining/)
    expect(screen.queryByText(/estimated exchange rate/)).not.toBeInTheDocument()
  })

  it.each([
    [
      'parity fallback',
      {
        source: 'parity_fallback' as const,
        reference: 'parity fallback: no exchange rate configured',
      },
      'No exchange rate is configured, so costs use at least parity plus the 5% margin.',
    ],
    [
      'stale rate',
      { source: 'environment' as const, as_of: '2026-09-01', stale: true },
      'The exchange rate is older than 30 days, so it is treated as an estimate',
    ],
  ])('explains an estimated rate: %s', async (_name, fx, message) => {
    const settings = aiSettings()
    fakeApi({ aiSettings: { ...settings, fx: { ...settings.fx, ...fx } } })
    renderApp('/settings')
    expect(await screen.findByRole('note')).toHaveTextContent(message)
  })

  it('never shows credentials and explains a missing API key', async () => {
    const api = fakeApi({ aiSettings: withoutKey(aiSettings(), 'openai') })
    renderApp('/settings')

    const openai = await screen.findByRole('radio', { name: /OpenAI/ })
    expect(openai).toBeDisabled()
    expect(within(openai).getByText('API key missing')).toBeInTheDocument()
    expect(within(openai).getByText('OPENAI_API_KEY')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /key/i })).not.toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/sk-/)

    await userEvent.click(openai)
    expect(api.sent('PATCH', '/ai/settings')).toHaveLength(0)
  })

  it('switches between verified models', async () => {
    const api = fakeApi()
    renderApp('/settings')

    const select = await screen.findByLabelText('Model')
    await userEvent.selectOptions(select, 'gpt-6.1-terra')
    await waitFor(() => expect(screen.getByLabelText('Model')).toHaveValue('gpt-6.1-terra'))
    expect(api.sent('PATCH', '/ai/settings')[0]?.body).toEqual({ model: 'gpt-6.1-terra' })
    expect(api.sent('PATCH', '/ai/settings')[0]?.csrf).toBe('csrf-1')
    await userEvent.selectOptions(screen.getByLabelText('Model'), 'gpt-6-luna')
    await waitFor(() => expect(screen.getByLabelText('Model')).toHaveValue('gpt-6-luna'))
    expect(api.sent('PATCH', '/ai/settings').at(-1)?.body).toEqual({ model: 'gpt-6-luna' })
  })

  it('shows an unverified provider as not verified and never selects it', async () => {
    // Anthropic has a key but no verified model, so it is unavailable.
    const api = fakeApi()
    renderApp('/settings')

    const anthropic = await screen.findByRole('radio', { name: /Anthropic/ })
    expect(anthropic).toBeDisabled()
    expect(within(anthropic).getByText('Not verified')).toBeInTheDocument()
    expect(within(anthropic).queryByText('API key configured')).not.toBeInTheDocument()
    await userEvent.click(anthropic)
    expect(api.sent('PATCH', '/ai/settings')).toHaveLength(0)

    const openai = screen.getByRole('radio', { name: /OpenAI/ })
    expect(openai).toBeEnabled()
    expect(within(openai).getByText('API key configured')).toBeInTheDocument()
  })

  it('separates documented details from live access for the selected model', async () => {
    fakeApi()
    renderApp('/settings')
    expect(
      await screen.findByText(
        /Details checked against OpenAI's documentation on 2026-11-12\. Access with your API key has not been tested yet\./,
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('explains an unverified stored selection without replacing it', async () => {
    // A selection stored before Anthropic became unverified.
    const api = fakeApi({
      aiSettings: aiSettings({ provider: 'anthropic', model: 'claude-opus-5-5' }),
    })
    renderApp('/settings')

    expect(
      await screen.findByText(
        'Your selected model, claude-opus-5-5, is not available: its details have not been verified. Choose another model.',
      ),
    ).toHaveAttribute('role', 'alert')
    const select = screen.getByLabelText('Model')
    expect(select).toHaveValue('claude-opus-5-5') // still the stored value
    const options = within(select).getAllByRole('option')
    expect(options.map((o) => o.textContent)).toEqual([
      'Claude Opus 5.5 — unverified',
      'Claude Haiku 5.5 — unverified',
    ])
    expect(options.every((o) => (o as HTMLOptionElement).disabled)).toBe(true)
    // No unverified price, capability or placeholder text anywhere on the page.
    expect(document.body.textContent).not.toMatch(/null|NaN|\$ |\$0 |128000|1050000/)
    expect(screen.queryByText(/Details checked against/)).not.toBeInTheDocument()
    expect(api.sent('PATCH', '/ai/settings')).toHaveLength(0)
  })

  it('renders verified prices, but never null ones', async () => {
    // A verified model whose prices are null (not published) shows no price text.
    const settings = aiSettings()
    settings.providers[1]!.models = [
      verifiedModel('gpt-6-luna', 'GPT-6 Luna', [0.1, 0.5]),
      verifiedModel('gpt-6.1-terra', 'GPT-6.1 Terra', [1, 5], {
        input_per_mtok_usd: null,
        output_per_mtok_usd: null,
      }),
    ]
    fakeApi({ aiSettings: settings })
    renderApp('/settings')

    const select = await screen.findByLabelText('Model')
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['GPT-6 Luna · $0.1 in / $0.5 out per 1M tokens', 'GPT-6.1 Terra'])
    expect(document.body.textContent).not.toMatch(/null|NaN/)
  })

  it('validates null prices and capabilities, and still rejects bad ones', async () => {
    // The Zod schema accepts explicit nulls and rejects non-numeric prices.
    fakeApi()
    const parsed = await fetchAiSettings()
    const opus = parsed.providers[0]!.models[0]!
    expect(opus.input_per_mtok_usd).toBeNull()
    expect(opus.context_window_tokens).toBeNull()
    expect(opus.reasoning_efforts).toBeNull()

    const broken = aiSettings()
    broken.providers[0]!.models = [
      { ...unverifiedModel('x', 'X'), input_per_mtok_usd: 'free' as unknown as number },
    ]
    fakeApi({ aiSettings: broken })
    await expect(fetchAiSettings()).rejects.toThrow()

    const missing = aiSettings()
    const withoutPrice: Partial<AiModel> = unverifiedModel('y', 'Y')
    delete withoutPrice.input_per_mtok_usd
    missing.providers[0]!.models = [withoutPrice as AiModel]
    fakeApi({ aiSettings: missing })
    await expect(fetchAiSettings()).rejects.toThrow() // null is explicit, never omitted
  })

  it('updates the budget, output limit and spending cap together', async () => {
    const api = fakeApi()
    renderApp('/settings')

    const save = await screen.findByRole('button', { name: 'Save changes' })
    expect(save).toBeDisabled()
    const amount = screen.getByLabelText('Monthly budget (EUR)')
    await userEvent.clear(amount)
    await userEvent.type(amount, '15')
    const tokens = screen.getByLabelText('Maximum output tokens per reply')
    await userEvent.clear(tokens)
    await userEvent.type(tokens, '2048')
    await userEvent.click(screen.getByRole('checkbox', { name: /Block new requests/ }))
    expect(screen.getByText(/keeps working past the budget/)).toBeInTheDocument()
    await userEvent.click(save)

    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[0]?.body).toEqual({
        monthly_budget_eur: 15,
        max_output_tokens: 2048,
        hard_limit_enabled: false,
      }),
    )
    await waitFor(() => expect(screen.getByLabelText('Monthly budget (EUR)')).toHaveValue(15))
    expect(await screen.findByText(/of €15\.00/)).toBeInTheDocument()
  })

  it('chooses the model that reads email, says who gets it, and turns it off', async () => {
    const api = fakeApi()
    renderApp('/settings')

    const model = await screen.findByLabelText('Model that reads your email')
    expect(model).toHaveValue('')
    expect(within(model).getByRole('option', { name: /Anthropic: Claude Haiku/ })).toBeDisabled()
    const save = screen.getByRole('button', { name: 'Save email settings' })
    expect(save).toBeDisabled()

    await userEvent.selectOptions(model, 'openai/gpt-6-luna')
    expect(model).toHaveAccessibleDescription(/start of the text .* are sent to OpenAI/)
    const daily = screen.getByLabelText('Daily limit (EUR)')
    await userEvent.clear(daily)
    await userEvent.type(daily, '0.25')
    await userEvent.click(save)
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[0]?.body).toEqual({
        background_provider: 'openai',
        background_model: 'gpt-6-luna',
        background_daily_eur: 0.25,
      }),
    )

    // The form is rebuilt with what was saved.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save email settings' })).toBeDisabled(),
    )
    await userEvent.selectOptions(screen.getByLabelText('Model that reads your email'), '')
    await userEvent.click(screen.getByRole('button', { name: 'Save email settings' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[1]?.body).toEqual({
        background_provider: null,
        background_model: null,
        background_daily_eur: 0.25,
      }),
    )
  })

  it('writes drafts before they are asked for only if it is turned on', async () => {
    const api = fakeApi({
      aiSettings: aiSettings({ background_provider: 'openai', background_model: 'gpt-6-luna' }),
    })
    renderApp('/settings')
    const box = await screen.findByRole('checkbox', { name: /Write a draft for each email/ })
    expect(box).not.toBeChecked()
    expect(box).toHaveAccessibleName(/Nothing is sent to anyone else until you approve it/)
    await userEvent.click(box)
    await userEvent.click(screen.getByRole('button', { name: 'Save email settings' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[0]?.body).toMatchObject({ auto_draft: true }),
    )
    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: /Write a draft for each email/ })).toBeChecked(),
    )
  })

  it('chooses another model to write, says what it gets, and goes back to the same one', async () => {
    const api = fakeApi({
      aiSettings: aiSettings({ background_provider: 'openai', background_model: 'gpt-6-luna' }),
    })
    renderApp('/settings')

    const writer = await screen.findByLabelText('Model that writes your drafts')
    expect(writer).toHaveValue('')
    expect(writer).toHaveAccessibleDescription(/instructions are sent to OpenAI\.$/)
    const other = within(writer)
      .getAllByRole<HTMLOptionElement>('option')
      .find((o) => !o.disabled && o.value !== '' && o.value !== 'openai/gpt-6-luna')!
    await userEvent.selectOptions(writer, other)
    expect(writer).toHaveAccessibleDescription(/cannot sort, within the daily limit/)
    await userEvent.click(screen.getByRole('button', { name: 'Save email settings' }))
    const [provider, model] = other.value.split('/')
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[0]?.body).toEqual({
        writer_provider: provider,
        writer_model: model,
        background_daily_eur: 0.1,
      }),
    )

    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save email settings' })).toBeDisabled(),
    )
    await userEvent.selectOptions(screen.getByLabelText('Model that writes your drafts'), '')
    await userEvent.click(screen.getByRole('button', { name: 'Save email settings' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[1]?.body).toEqual({
        writer_provider: null,
        writer_model: null,
        background_daily_eur: 0.1,
      }),
    )
  })

  it('says when the model that reads email stopped being available', async () => {
    const api = fakeApi({
      aiSettings: withoutKey(
        aiSettings({ background_provider: 'openai', background_model: 'gpt-6-luna' }),
        'openai',
      ),
    })
    renderApp('/settings')

    const model = await screen.findByLabelText('Model that reads your email')
    expect(model).toHaveValue('openai/gpt-6-luna')
    const form = model.closest('form')!
    expect(within(form).getByRole('alert')).toHaveTextContent('its provider has no API key')
    // The limit can still be changed without choosing the model again.
    const daily = within(form).getByLabelText('Daily limit (EUR)')
    await userEvent.clear(daily)
    await userEvent.type(daily, '0.05')
    await userEvent.click(within(form).getByRole('button', { name: 'Save email settings' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings')[0]?.body).toEqual({ background_daily_eur: 0.05 }),
    )
  })

  it('reports a blocked budget and rejected values', async () => {
    fakeApi(
      {
        budget: budget({
          spent_eur: 10.4,
          remaining_eur: 0,
          percent: 104,
          reached: [50, 80, 100],
          blocked: true,
        }),
      },
      { 'PATCH /ai/settings': invalid },
    )
    renderApp('/settings')

    expect(await screen.findByText(/new requests are blocked/)).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Monthly AI budget used' })).toHaveAttribute(
      'aria-valuenow',
      '100',
    )
    const amount = screen.getByLabelText('Monthly budget (EUR)')
    await userEvent.clear(amount)
    await userEvent.type(amount, '20')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText(/That value is not allowed/)).toBeInTheDocument()
  })

  it('saves the personality of the assistant and removes it', async () => {
    const api = fakeApi()
    renderApp('/settings')
    const text = await screen.findByRole('textbox', { name: 'Personality' })
    const save = screen.getByRole('button', { name: 'Save personality' })
    expect(save).toBeDisabled()
    await userEvent.type(text, 'Start with «Respuesta.» ')
    await userEvent.click(save)
    await waitFor(() => expect(save).toBeDisabled())
    await userEvent.clear(text)
    await userEvent.click(save)
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings').map((call) => call.body)).toEqual([
        { personality: 'Start with «Respuesta.»' },
        { personality: '' },
      ]),
    )
  })

  it('shows an error with retry when settings cannot be loaded', async () => {
    let failing = true
    fakeApi(
      {},
      { 'GET /ai/settings': () => (failing ? serverError() : Response.json(aiSettings())) },
    )
    renderApp('/settings')
    expect(await screen.findByText('Settings could not be loaded')).toBeInTheDocument()
    failing = false
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('radiogroup', { name: 'AI provider' })).toBeInTheDocument()
  })

  it('formats small amounts with enough precision', () => {
    expect(formatEur(0.014, 'en-GB')).toBe('€0.014')
    expect(formatEur(12.5, 'en-GB')).toBe('€12.50')
    expect(formatEur(0, 'en-GB')).toBe('€0.00')
    expect(formatEur(3, 'not a locale')).toContain('3')
  })
})
