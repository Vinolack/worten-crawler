部署 (Docker)
```
docker build -t worten-scraper .
docker run -d -p 8080:8080 --name worten-service worten-scraper
```
启动服务:
```
uvicorn src.main:app --host 0.0.0.0 --port 8080
```