# Apple Pay via Stripe Connect por estabelecimento

Em **Titulares financeiros → Estabelecimentos**, o parceiro seleciona **Conectar com a Stripe** na loja. A autorização OAuth da conta Stripe Standard permite escolher uma conta existente ou começar seu cadastro no Stripe. Quando pagamentos, cartão e repasses estiverem liberados, use **Ativar Apple Pay** para registrar ou validar o domínio do checkout na conta conectada.

`GATEWAY_PAGAMENTOS` na API seleciona o provedor das novas compras do Client. O padrão `MERCADO_PAGO` usa as contas Mercado Pago conectadas das lojas. As compras antigas continuam usando as referências do provedor original para consultar, confirmar ou estornar.

Com `GATEWAY_PAGAMENTOS=STRIPE`, o Client oferece Apple Pay para produtos nas lojas com integração ativa e Pix na loja configurada. O cartão comum e os ingressos ainda não têm integração de checkout via Stripe. No iPhone, o app abre a página segura pelo Safari integrado. A API reserva os benefícios e registra a venda antes da captura.

A API calcula `application_fee_amount` a partir do total cobrado e de `loja.vrtaxaprod`, arredondando em centavos. A conta Stripe conectada recebe o total menos a comissão do Clubbar e a tarifa da Stripe.

## Configuração por ambiente

- Preencha as variáveis `STRIPE_CONNECT_*` do arquivo `.env.example` no serviço da API. Use a mesma modalidade para as chaves OAuth, da API, publicável e do webhook. Mantenha a assinatura configurada enquanto houver checkouts Stripe pendentes.
- Cadastre no Stripe Connect a URL de redirecionamento `<STRIPE_CONNECT_BASE_URL>/stripe-connect/lojas/callback`. Para a chave OAuth, use escrita em **Connect OAuth**. Para a chave da API, use leitura de **Accounts** na plataforma e escrita em **Payment Intents** e **Payment Method Domains** nas contas conectadas.
- Configure um webhook para eventos de **contas conectadas** em `<STRIPE_CONNECT_BASE_URL>/pagamentos/apple-pay/stripe/webhook`. Inscreva `account.application.deauthorized`, `payment_intent.amount_capturable_updated`, `payment_intent.succeeded` e `payment_intent.canceled`.
- Configure `STRIPE_CONNECT_CLIENT_URL` com a origem HTTPS do Clubbar Client. Use a origem da API para `STRIPE_CONNECT_BASE_URL`. O domínio registrado para Apple Pay é o domínio da API, que serve a página de pagamento.
- A disponibilidade em produção é definida pela ativação do Apple Pay na conta Stripe de cada estabelecimento. Os campos opcionais `STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO` e `STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO` servem para implantações que precisam limitar temporariamente a loja ou o cliente.

Os estornos das vendas via Stripe são tratados pelo suporte no Stripe nesta versão.
