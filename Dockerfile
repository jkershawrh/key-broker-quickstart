FROM registry.access.redhat.com/ubi9/python-312:9.6

WORKDIR /app
COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/broker.py src/policy.yaml ./

USER 1001
EXPOSE 8080
ENV BROKER_CONFIG=/app/policy.yaml
CMD ["python3", "-u", "broker.py"]
