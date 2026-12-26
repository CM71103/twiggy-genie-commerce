import { createServer } from 'node:http';
import { Agent } from '@mastra/core/agent';
import { createTool } from '@mastra/core/tools';
import { jsonSchema } from 'ai';
import { createOpenAICompatible } from '@ai-sdk/openai-compatible';

if (process.env.GEMINI_API_KEY && !process.env.GOOGLE_GENERATIVE_AI_API_KEY) {
  process.env.GOOGLE_GENERATIVE_AI_API_KEY = process.env.GEMINI_API_KEY;
}

const gemini = new Agent({
  id: 'genie',
  name: 'Genie',
  instructions: 'Use the provided tools to help the customer find their next meal.',
  model: process.env.GENIE_MASTRA_MODEL || 'google/gemini-2.5-flash',
});

const lightning = process.env.NVIDIA_API_KEY ? new Agent({
  id: 'genie-lightning',
  name: 'Genie',
  instructions: 'Use the provided tools to help the customer find their next meal.',
  model: createOpenAICompatible({
    name: 'nvidia',
    baseURL: 'https://integrate.api.nvidia.com/v1',
    includeUsage: true,
    apiKey: process.env.NVIDIA_API_KEY,
  }).chatModel('nvidia/nemotron-3.5-lightning-30b-a3b'),
}) : null;

const allowedTools = new Set([
  'search_restaurants', 'get_menu', 'add_to_cart', 'view_cart',
  'preview_order', 'track_order', 'cancel_order', 'interpret_request',
]);
const minStepInterval = Math.max(0, Number(process.env.MASTRA_MIN_STEP_INTERVAL_MS) || 0);
let nextStepAt = 0;

async function paceModelStep() {
  if (!minStepInterval) return;
  const now = Date.now();
  const start = Math.max(now, nextStepAt);
  nextStepAt = start + minStepInterval;
  if (start > now) await new Promise(resolve => setTimeout(resolve, start - now));
}

function readPayload(request) {
  return new Promise((resolve, reject) => {
    const parts = [];
    let bytes = 0;
    request.on('data', part => {
      bytes += part.length;
      if (bytes > 4 * 1024 * 1024) {
        reject(new Error('Payload too large'));
        return;
      }
      parts.push(part);
    });
    request.on('error', reject);
    request.on('end', () => {
      try {
        resolve(JSON.parse(Buffer.concat(parts).toString('utf8')));
      } catch (error) {
        reject(error);
      }
    });
  });
}

async function runModel(agent, messages, clientTools, signal, emit) {
  const output = await agent.stream(messages, {
    clientTools, maxSteps: 1, maxRetries: 0, abortSignal: signal,
    ...(clientTools.interpret_request ? { toolChoice: 'required' } : {}),
    ...(agent === lightning ? { modelSettings: { maxOutputTokens: 1024, maxRetries: 0 } } : {}),
  });
  let text = '';
  const calls = [];
  for await (const chunk of output.fullStream) {
    const payload = chunk.payload;
    if (chunk.type === 'text-delta') {
      text += payload.text;
      emit?.('delta', payload.text);
    } else if (chunk.type === 'tool-call') {
      calls.push({
        id: payload.toolCallId, name: payload.toolName, input: payload.args ?? {},
        providerOptions: payload.providerMetadata,
      });
    } else if (chunk.type === 'error') {
      throw payload.error;
    }
  }
  signal.throwIfAborted();
  if (clientTools.interpret_request && (calls.length !== 1 || calls[0].name !== 'interpret_request' || typeof calls[0].input?.action !== 'string')) {
    throw new Error('Missing intent tool call');
  }
  if (!text.trim() && !calls.length) throw new Error('Empty model response');
  return {text, calls, usage: await output.usage};
}

async function serve(request, response) {
  if (request.method === 'GET' && request.url === '/health') {
    response.writeHead(204).end();
    return;
  }
  if (request.method !== 'POST' || request.url !== '/turn') {
    response.writeHead(404).end();
    return;
  }

  let messages, tools;
  try {
    ({ messages, tools } = await readPayload(request));
    if (!Array.isArray(messages) || !Array.isArray(tools) ||
        !tools.every(tool => allowedTools.has(tool?.name) && tool.schema?.type === 'object')) {
      throw new Error('Invalid model turn');
    }
  } catch {
    response.writeHead(400).end();
    return;
  }

  const controller = new AbortController();
  response.on('close', () => controller.abort());
  response.writeHead(200, { 'Content-Type': 'application/x-ndjson', 'Cache-Control': 'no-store' });
  response.flushHeaders();
  const emit = (type, data) => {
    if (!response.destroyed) response.write(JSON.stringify({ type, data }) + '\n');
  };

  try {
    // Client tools have schemas and no execute handlers. LangGraph executes them over MCP.
    const clientTools = Object.fromEntries(tools.map(tool => [tool.name, createTool({
      id: tool.name,
      description: tool.description,
      inputSchema: jsonSchema(tool.schema),
    })]));
    if (lightning) {
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]);
        const result = await runModel(lightning, messages, clientTools, signal);
        emit('usage', result.usage);
        emit('answer', {text: result.text, calls: result.calls});
        return;
      } catch (error) {
        if (controller.signal.aborted) return;
        console.warn('NVIDIA model step failed; trying Gemini', error?.name, error?.statusCode);
      }
    }
    await paceModelStep();
    if (controller.signal.aborted) return;
    const result = await runModel(gemini, messages, clientTools, controller.signal, emit);
    emit('usage', result.usage);
    emit('answer', {text: result.text, calls: result.calls});
  } catch (error) {
    console.error('Mastra model step failed', error?.name, error?.statusCode);
    emit('error', { status: error?.statusCode });
  } finally {
    response.end();
  }
}

createServer(serve).listen(Number(process.env.MASTRA_PORT || 8100), process.env.MASTRA_HOST || '127.0.0.1');
