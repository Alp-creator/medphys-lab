// Analytic stage for the equipment viewer. Distances are in metres.
Shader "MedPhys/Stage"
{
    SubShader
    {
        Tags { "RenderType"="Opaque" "RenderPipeline"="UniversalPipeline" }
        Cull Off
        Pass
        {
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            struct V { float4 pos : SV_POSITION; float2 p : TEXCOORD0; };
            V vert(float4 p : POSITION)
            {
                V o;
                o.pos = TransformObjectToHClip(p.xyz);
                o.p = TransformObjectToWorld(p.xyz).xz;
                return o;
            }

            float lineAt(float d, float width)
            {
                return 1 - smoothstep(width, width + max(fwidth(d), 0.001), abs(d));
            }

            half4 frag(V i) : SV_Target
            {
                float2 p = i.p;
                float d = length(p);
                float az = atan2(p.y,p.x);
                float2 g = abs(frac(p*2.0+0.5)-0.5) / max(fwidth(p*2.0),0.0001);
                float fade = exp(-0.04*d*d);
                float3 bg = float3(.013, .028, .060);
                float3 c = bg + float3(.003,.072,.106)*fade;
                c += float3(.011,.026,.047) * (1-smoothstep(.0,1.15,min(g.x,g.y))) * fade;
                c += float3(.01,.08,.11) * exp(-abs(d-2.23)*7.0);
                float stroke = lineAt(d-2.23,.008) + .23*lineAt(d-2.43,.003);
                float marks = smoothstep(.93,1.,cos(az*120)) * lineAt(d-2.345,.028);
                float major = smoothstep(.993,1.,cos(az*12)) * lineAt(d-2.34,.065);
                c += float3(.06,.73,.86) * (.68*stroke + .39*marks + .52*major);
                c *= 1-.84*exp(-dot(p*float2(1.55,.86),p*float2(1.55,.86)));
                return half4(c,1);
            }
            ENDHLSL
        }
    }
}
