FROM python:3.12-slim

WORKDIR /app

# сначала зависимости: так Docker кэширует этот слой и не ставит их заново при каждой правке кода
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
