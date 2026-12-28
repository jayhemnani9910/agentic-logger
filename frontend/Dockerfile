# Built once, so starting the dashboard needs no network and writes nothing into this folder
FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG REACT_APP_API_URL=http://localhost:8000
RUN npm run build

FROM busybox:1.37
COPY --from=build /app/build /www
USER nobody
CMD ["httpd", "-f", "-p", "3000", "-h", "/www"]
