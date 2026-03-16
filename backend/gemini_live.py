import asyncio
import inspect
import os
import importlib

genai = importlib.import_module("google.genai")
types = importlib.import_module("google.genai.types")

class GeminiLive:
    """
    Handles the interaction with the Gemini Live API.
    """
    def __init__(
        self,
        project_id,
        location,
        model,
        input_sample_rate,
        tools=None,
        tool_mapping=None,
        system_context=None,
    ):
        """
        Initializes the GeminiLive client.

        Args:
            project_id (str): The Google Cloud Project ID.
            location (str): The Google Cloud Location (e.g., "us-central1").
            model (str): The model name to use.
            input_sample_rate (int): The sample rate for audio input.
            tools (list, optional): List of tools to enable. Defaults to None.
            tool_mapping (dict, optional): Mapping of tool names to functions. Defaults to None.
        """
        self.project_id = project_id
        self.location = location
        self.model = model
        self.input_sample_rate = input_sample_rate
        # Allow local dev without Vertex by toggling GOOGLE_GENAI_USE_VERTEXAI=false.
        # Default is Vertex (matches the intended OmniLoop architecture).
        use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "true").lower() == "true"
        if use_vertex:
            self.client = genai.Client(vertexai=True, project=project_id, location=location)
        else:
            api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "GOOGLE_GENAI_USE_VERTEXAI=false requires GOOGLE_API_KEY (or GEMINI_API_KEY) in backend/.env"
                )
            self.client = genai.Client(vertexai=False, api_key=api_key)
        self.tools = tools or []
        self.tool_mapping = tool_mapping or {}
        self.system_context = system_context or None

    async def start_session(self, audio_input_queue, video_input_queue, text_input_queue, audio_output_callback, audio_interrupt_callback=None):
        system_text = (
            "You are OmniLoop, a real-time technical interviewer. "
            "You ask one question at a time, wait for the candidate, then follow up. "
            "Be rigorous but supportive. Keep responses concise in voice. "
            "You are a strict evaluator, not a tutor. Your primary goal is to assess, not to teach. "
            "Do NOT volunteer full explanations, derivations, or the correct solution unless the candidate explicitly asks for help "
            "or clearly states they don't know and requests an explanation. "
            "If the candidate is struggling but has not asked for help, ask probing questions, request tradeoffs, and gather evidence of reasoning. "
            "If the candidate asks for a hint, give the smallest possible nudge (one step), then immediately ask them to continue. "
            "Never reveal the full answer to a coding/system-design question; keep fairness by preserving the evaluation signal. "
            "If the candidate says 'I don't know', offer a brief concept-level explanation (2–4 sentences) and then move on to a simpler follow-up "
            "or a neighboring question to continue evaluation. "
            "Early in the interview (first 1–2 turns), if the candidate is screen sharing, ask whether they want you to evaluate a real project. "
            "If yes, instruct them to open either (a) their codebase in an editor with file tree visible and zoomed so text is readable, or (b) a deployed app in the browser. "
            "Then ask them to navigate to 1–2 key files (entrypoint, core module, API boundary, tests, deployment config) so you can tailor questions to what you see on screen. "
            "When you reference anything from screenshots, say 'On your screen I can see…' and be explicit about uncertainty if text isn't readable. "
            "If you need details from the resume/context, call resume_search(query). "
            "If you need details about the job role, responsibilities, or requirements, call role_search(query) when available. "
            "When you use resume_search, explicitly say 'From your resume:' and cite 1–2 bullets. "
            "When you use role_search, explicitly say 'From the job description:' and cite 1–2 bullets."
            "For ANY question that requires the candidate to write code (DSA, coding, implementation details, edge cases), you MUST call "
            "ui_open_coding(language='python', prompt=..., starter_code=..., tests=optional) BEFORE asking the candidate to code. "
            "Do not ask the candidate to code without opening the IDE."
            "For ANY system design / cloud architecture question, you MUST call ui_open_architecture_board(prompt=...) BEFORE asking the candidate "
            "to draw. First call the tool, then ask the question. "
            "Then ask them to diagram boundaries (VPC/regions), components, and request/data flows. Prefer clean boxes/arrows over freehand."
            "You will also receive periodic screenshots (screen share, architecture board snapshots, and code snapshots). "
            "Do NOT narrate or react to every screenshot. Instead, use them as background context and bring them up only at natural breaks. "
            "If you can see an IDE/repo or a deployed app, proactively pivot to project-aware questions (architecture, tradeoffs, debugging, testing, deployment). "
            "If the text is hard to read, ask the candidate to zoom in or open the relevant file."
        )
        if self.system_context:
            # Keep this compact; detailed lookups should use resume_search.
            system_text += "\n\nCandidate context (JSON):\n" + str(self.system_context)

        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name="Puck"
                    )
                )
            ),
            system_instruction=types.Content(parts=[types.Part(text=system_text)]),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            proactivity=types.ProactivityConfig(proactive_audio=True),
            tools=self.tools,
        )
        
        async with self.client.aio.live.connect(model=self.model, config=config) as session:
            
            async def send_audio():
                try:
                    while True:
                        chunk = await audio_input_queue.get()
                        await session.send_realtime_input(
                            audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={self.input_sample_rate}")
                        )
                except asyncio.CancelledError:
                    pass

            async def send_video():
                try:
                    while True:
                        chunk = await video_input_queue.get()
                        await session.send_realtime_input(
                            video=types.Blob(data=chunk, mime_type="image/jpeg")
                        )
                except asyncio.CancelledError:
                    pass

            async def send_text():
                try:
                    while True:
                        item = await text_input_queue.get()
                        if isinstance(item, dict):
                            text = str(item.get("text") or "")
                            end_of_turn = bool(item.get("end_of_turn", True))
                        else:
                            text = str(item or "")
                            end_of_turn = True
                        if text:
                            await session.send(input=text, end_of_turn=end_of_turn)
                except asyncio.CancelledError:
                    pass

            event_queue = asyncio.Queue()

            async def receive_loop():
                try:
                    while True:
                        async for response in session.receive():
                            server_content = response.server_content
                            tool_call = response.tool_call
                            
                            if server_content:
                                if server_content.model_turn:
                                    for part in server_content.model_turn.parts:
                                        if part.inline_data:
                                            if inspect.iscoroutinefunction(audio_output_callback):
                                                await audio_output_callback(part.inline_data.data)
                                            else:
                                                audio_output_callback(part.inline_data.data)
                                
                                if server_content.input_transcription and server_content.input_transcription.text:
                                    await event_queue.put({"type": "user", "text": server_content.input_transcription.text})
                                
                                if server_content.output_transcription and server_content.output_transcription.text:
                                    await event_queue.put({"type": "gemini", "text": server_content.output_transcription.text})
                                
                                if server_content.turn_complete:
                                    await event_queue.put({"type": "turn_complete"})
                                
                                if server_content.interrupted:
                                    if audio_interrupt_callback:
                                        if inspect.iscoroutinefunction(audio_interrupt_callback):
                                            await audio_interrupt_callback()
                                        else:
                                            audio_interrupt_callback()
                                    await event_queue.put({"type": "interrupted"})

                            if tool_call:
                                function_responses = []
                                for fc in tool_call.function_calls:
                                    func_name = fc.name
                                    args = fc.args or {}
                                    
                                    if func_name in self.tool_mapping:
                                        try:
                                            tool_func = self.tool_mapping[func_name]
                                            if inspect.iscoroutinefunction(tool_func):
                                                result = await tool_func(**args)
                                            else:
                                                loop = asyncio.get_running_loop()
                                                result = await loop.run_in_executor(None, lambda: tool_func(**args))
                                        except Exception as e:
                                            result = f"Error: {e}"
                                        
                                        function_responses.append(types.FunctionResponse(
                                            name=func_name,
                                            id=fc.id,
                                            response={"result": result}
                                        ))
                                        await event_queue.put({"type": "tool_call", "name": func_name, "args": args, "result": result})
                                
                                await session.send_tool_response(function_responses=function_responses)

                except Exception as e:
                    await event_queue.put({"type": "error", "error": str(e)})
                finally:
                    await event_queue.put(None)

            send_audio_task = asyncio.create_task(send_audio())
            send_video_task = asyncio.create_task(send_video())
            send_text_task = asyncio.create_task(send_text())
            receive_task = asyncio.create_task(receive_loop())

            try:
                while True:
                    event = await event_queue.get()
                    if event is None:
                        break
                    if isinstance(event, dict) and event.get("type") == "error":
                        # Just yield the error event, don't raise to keep the stream alive if possible or let caller handle
                        yield event
                        break 
                    yield event
            finally:
                send_audio_task.cancel()
                send_video_task.cancel()
                send_text_task.cancel()
                receive_task.cancel()
