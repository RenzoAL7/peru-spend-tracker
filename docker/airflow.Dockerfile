# La imagen completa trae 30 proveedores (Google, AWS, Azure...) y pesa 3.3 GB. Los DAGs solo usan el
# de Kubernetes y Airflow guarda su estado en Postgres: con esos dos quedan 1.4 GB.
FROM apache/airflow:slim-3.4.0-python3.12
RUN pip install --no-cache-dir "apache-airflow==3.4.0" \
    apache-airflow-providers-cncf-kubernetes apache-airflow-providers-postgres \
    --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt
COPY airflow/dags /opt/airflow/dags
