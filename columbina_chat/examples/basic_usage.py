from columbina_engine import ColumbinaEngine


engine = ColumbinaEngine(
    model_path=r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf"
)

response = engine.generate(
    user_input="What have you been thinking about?",
    history=[
        {"role": "user", "content": "Are you tired?"},
        {"role": "assistant", "content": "Not tired. Only quieter than usual."},
    ],
)

print(response)
