FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m pip uninstall -y pip
COPY main.py login.py fulfilment.py ./
USER 10001
CMD ["python", "-u", "main.py"]
