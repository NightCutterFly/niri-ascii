#language slang 2026
// Чёрная контрастная обводка вокруг светлого/белого текста в Kitty
// при прозрачном фоне (или светлой подложке).

import kitty_custom_shader_types;

static const float3 LUMA_W = float3(0.2126f, 0.7152f, 0.0722f);

float
bright_glyph_mask(float4 premul, float bg_luma) {
    float a = premul.a;
    float3 rgb = premul.rgb / max(a, 1e-4f);
    float luma = dot(rgb, LUMA_W);
    return smoothstep(0.16f, 0.42f, luma - bg_luma) * smoothstep(0.50f, 0.90f, a);
}

public float4
fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float bg_luma = dot(d.background.rgb, LUMA_W);
    float cur_luma = dot(color.rgb, LUMA_W);

    // Активируем обводку, когда окно прозрачное (background_opacity < 0.96)
    // или когда у темы светлый фон.
    float active = max(
        smoothstep(0.96f, 0.76f, color.a),
        smoothstep(0.18f, 0.35f, bg_luma)
    );
    if (active <= 0.001f) {
        return color;
    }

    float self_bright = smoothstep(0.14f, 0.36f, cur_luma - bg_luma) * smoothstep(0.52f, 0.88f, color.a);
    if (self_bright >= 0.99f) {
        return color;
    }

    float2 px = 1.0f / max(float2(d.viewport_size_pixels), float2(1.0f));

    // 8 соседей вокруг пикселя: 4 кардинальных (вес 1.0) + 4 диагональных (вес 0.78)
    float m = 0.0f;
    m = max(m, bright_glyph_mask(t.backbuffer.Sample(t.pos + float2( px.x,  0.0f)), bg_luma));
    m = max(m, bright_glyph_mask(t.backbuffer.Sample(t.pos + float2(-px.x,  0.0f)), bg_luma));
    m = max(m, bright_glyph_mask(t.backbuffer.Sample(t.pos + float2( 0.0f,  px.y)), bg_luma));
    m = max(m, bright_glyph_mask(t.backbuffer.Sample(t.pos + float2( 0.0f, -px.y)), bg_luma));
    m = max(m, 0.78f * bright_glyph_mask(t.backbuffer.Sample(t.pos + float2( px.x,  px.y)), bg_luma));
    m = max(m, 0.78f * bright_glyph_mask(t.backbuffer.Sample(t.pos + float2(-px.x,  px.y)), bg_luma));
    m = max(m, 0.78f * bright_glyph_mask(t.backbuffer.Sample(t.pos + float2( px.x, -px.y)), bg_luma));
    m = max(m, 0.78f * bright_glyph_mask(t.backbuffer.Sample(t.pos + float2(-px.x, -px.y)), bg_luma));

    float outline = saturate(m * (1.0f - self_bright) * active);
    if (outline <= 0.001f) {
        return color;
    }

    float3 out_rgb = lerp(color.rgb, float3(0.0f, 0.0f, 0.0f), outline * 0.95f);
    float out_a = max(color.a, lerp(color.a, 0.92f, outline));
    return float4(out_rgb, out_a);
}
