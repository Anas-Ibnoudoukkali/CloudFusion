FROM node:22-bookworm-slim AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --include=dev

COPY index.html postcss.config.cjs tailwind.config.cjs tsconfig.json vite.config.ts ./
COPY public ./public
COPY src ./src
COPY tests ./tests
RUN npm run build

FROM nginx:1.30-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/ /usr/share/nginx/html/

EXPOSE 80
